# GitHub Issues

本项目的工单和规格说明保存在 [wozhendeshifwa/ai_queyang](https://github.com/wozhendeshifwa/ai_queyang/issues) 的 GitHub Issues 中。使用 GitHub CLI（`gh`）操作。

## 确认仓库

在仓库目录中运行 `gh`，由 Git 远端确定目标。每次会话首次建票前，用 `gh repo view --json nameWithOwner` 核对目标是 `wozhendeshifwa/ai_queyang`。若指向其他仓库，先查明原因并确认目标，避免向上游仓库或技能来源仓库误发工单。

## 常用操作

技能要求发布到跟踪器时创建 Issue，要求获取相关工单时读取正文、标签和评论。

| 操作 | 命令 |
| --- | --- |
| 创建 | `gh issue create --title "标题" --body "正文"`，多行正文可用 `--body-file` |
| 读取 | `gh issue view <n> --json number,title,body,labels,comments` |
| 筛选 | `gh issue list --state open --json number,title,body,labels,comments`，按需调整 `--state` 和 `--label` |
| 评论 | `gh issue comment <n> --body "说明"` |
| 添加或移除标签 | `gh issue edit <n> --add-label "标签"` 或 `gh issue edit <n> --remove-label "标签"` |
| 关闭 | 先评论说明原因，再运行 `gh issue close <n>`。对已关闭的工单执行 `close --comment` 可能成功退出却没有留下评论 |

## 子票和阻塞关系

优先使用 GitHub 原生关系。以下命令适用于 `gh` 2.94 及以上版本。

- 创建子票时加 `--parent <parent>`，已有子票用 `gh issue edit <parent> --add-sub-issue <child>`。
- 创建时加 `--blocked-by <n>,<n>`，已有工单用 `gh issue edit <child> --add-blocked-by <blocker>`。
- 用 `gh api repos/{owner}/{repo}/issues/<n> --jq .issue_dependencies_summary.blocked_by` 查询未关闭的阻塞项数量。若改用 `gh issue view <n> --json blockedBy`，只统计状态为 `OPEN` 的节点。全部阻塞项关闭后才能开始。

旧版 CLI 可使用 `gh api --method POST` 调用 `repos/{owner}/{repo}/issues/<parent>/sub_issues` 或 `repos/{owner}/{repo}/issues/<child>/dependencies/blocked_by`，分别传入 `-F sub_issue_id=<child-db-id>` 或 `-F issue_id=<blocker-db-id>`。通过 `gh api repos/{owner}/{repo}/issues/<n> --jq .id` 取得数字数据库 ID。

若仓库不支持原生关系，在子票正文顶部写明 `Part of #<parent>` 或 `Blocked by: #<n>, #<n>`，并在父票中维护子票清单。

## Pull requests as a triage surface

**PRs as a request surface: no.**

外部 PR 默认不进入分诊队列。Issue 和 PR 共用编号。仅有编号时先用 `gh pr view <n>` 判断类型，确认是 Issue 后用 `gh issue view <n>` 读取。

## Wayfinding operations

使用 `wayfinder` 时，一张带 `wayfinder:map` 的父票代表一张地图。子票按类型标记为 `wayfinder:research`、`wayfinder:prototype`、`wayfinder:grilling` 或 `wayfinder:task`。

按地图顺序选择第一张未关闭、未分配且没有未关闭阻塞项的子票。可用 `gh api --paginate repos/{owner}/{repo}/issues/<map>/sub_issues` 读取子票。认领时运行 `gh issue edit <n> --add-assignee @me`。解决后先评论并关闭子票，再将结论摘要和链接写回父票的 `Decisions so far`。
