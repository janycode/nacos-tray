# 版本检查取语义版本最高的正式版本

## Status

accepted

## Context

ADR 0012 把更新源固定为 `janycode/nacos-tray` 的 `/releases/latest`，并在「Considered Options」中否决了「列出仓库所有 Release 自己挑最新的」，理由是语义不如 latest 接口明确。

发布流水线每次发布都会把该 Release 标记为 `--latest`，而客户端只读 `/releases/latest`。两者叠加产生一个陷阱：在 `v2.3.0` 之后补发 `v2.2.1`，会让 `v2.2.1` 成为唯一的 latest，所有 `v2.2.0` 客户端因此收敛到 `v2.2.1`，之后再也看不到 `v2.3.0`——`compare_versions` 对更低的版本只会报「已是最新」。

「哪个版本最新」的正确判定方是按语义版本比较的客户端，而不是 GitHub 的 latest 标记。

## Decision

1. 版本检查改查 `/releases?per_page=100`，返回 Release 列表。
2. 遍历列表，跳过 `draft` 与 `prerelease`，解析 `vMAJOR.MINOR.PATCH`，取语义版本最高者作为候选。
3. 候选版本等于或低于当前版本时报「已是最新」；高于当前版本时再校验资产契约（`TrayNotify_<tag>.exe` 与 `SHA256SUMS.txt`、HTTPS）。
4. 列表为空或没有任何可解析的正式版本时报「不可更新」，不再把「查不到」与「网络失败」混为一谈。
5. 资产契约、SHA256 校验、下载顺序、临时助手替换与回滚策略均不变（继续遵从 ADR 0012 第 2、4、6 条）。
6. 发布流水线继续把新 Release 标记为 `--latest`：本决策之后它只影响 GitHub 页面的 Latest 徽章与手动下载入口，不再影响客户端的更新判断。

## Considered Options

- 工作流发布前比较版本，只有更高才 `--latest`：需要给 `release_contract.py` 增加跨 Release 的版本比较，复杂度转嫁到 CI，且仍依赖发布流程正确执行。
- 只文档记录「不要补发旧版本」：把约束建立在人的记性上，正是本次要消除的失效模式。
- 继续只用 `/releases/latest`：保留上述永久遮蔽陷阱。
- 客户端列出所有 Release 并取最高：即本决策，ADR 0012 曾否决；当时未考虑 latest 标记被补发操作改写的情形。

## Consequences

- 每次检查会拉取最多 100 条 Release 元数据，响应体变大，但仍远小于一次 exe 下载；未认证的 GitHub API 限额（每小时 60 次）对「启动一次 + 每 24 小时一次 + 手动」的节奏足够。
- 客户端不再受 `--latest` 标记影响，补发旧版本、手工改标记都不会让它走偏。
- `update_check` 的端点、请求构造、解析入口与 `evaluate_release` 相应改名，依赖它的下载、提示、安装与运行时测试同步更新。
- Release 数量超过 100 时只会考察第一页；当前仓库只有个位数 Release，不构成实际限制。
