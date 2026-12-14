# 缺氧 AI 玩家

这个本地控制器能观察殖民地、查找资料、选择研究问题和普通施工任务，按事前预测回读结果。你可以查看它为什么改选、为什么暂缓，也可以接管。游戏桥、实验桥和离线推演分别记录证据。

## 先看一次自主学习

检出后在仓库根目录运行，使用 Python 3.12 标准库。无需安装游戏、联网、模型密钥或玩家存档。

```powershell
python -B -X utf8 -m oni_ai.loop demo
```

留意报告中的同一个未见殖民地。AI 起初优先供氧，两个独立殖民地的观察支持通风后改选通风。随后一份提前登记的复验没有达到预期，AI 暂停了通风建议。最后的独立对照说明改变选择是否带来了可测量的收益。

[运行与验收指南](docs/loop.md)给出了保存与恢复、查看事前预测、切换游戏桥、预算核对和人工接管的命令。所有演示数据都是合成的。普通游戏进程没有沙盒实验权限。离线推演不能证明游戏内收益、存档保护或长期生存能力。

## 按用途查阅

| 要做什么 | 入口 |
| --- | --- |
| 理解决策、查资料、检查预测与反例 | [自主选题](docs/planning.md) · [经验库](docs/memory.md) · [离线模型和对照](docs/simulation.md) |
| 在受控进程测试或接入普通游戏 | [游戏桥](docs/game-bridge.md) · [施工、预算与接管](docs/player.md) |
| 核实运行边界 | [隔离决策](docs/adr/0001-isolate-game-experiments.md) · [独立实验区](docs/isolation.md) · [本机一次性会话](docs/local-session.md) |
| 观察保存、做成对实测 | [自动档轮换](docs/rotation.md) · [实验桥](docs/lab.md) · [原生验收记录](https://github.com/wozhendeshifwa/ai_queyang/issues/13) |
