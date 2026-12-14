# 缺氧 AI 玩家

## Agent skills

### Issue tracker

本项目的需求、问题和规格说明统一记录在 GitHub Issues。操作约定见 [docs/agents/issue-tracker.md](docs/agents/issue-tracker.md)。

### Triage labels

分诊沿用默认的五个状态标签，每张已分诊的票另选一个分类标签。映射见 [docs/agents/triage-labels.md](docs/agents/triage-labels.md)。

### Domain docs

采用单一上下文（single-context），术语表位于根目录 `GLOSSARY.md`，架构决策记录位于 `docs/adr/`。读取约定见 [docs/agents/domain.md](docs/agents/domain.md)。

## 领域文档维护

- 更新 ADR 前，审查现有记录的冗余和时效性，优先精简。删除已失效或被取代的 ADR，或明确标记为弃用，避免后续继续将其作为有效约束。
- 更新 `GLOSSARY.md`（文件名不区分大小写）前，先逐项判断现有词条是否属于本项目领域。合并重复词条，精简冗余内容，将非领域内容移至合适的文档，避免术语表膨胀。
