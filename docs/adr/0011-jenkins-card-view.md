# Jenkins 卡片视图复用全局视图配置

## Status

accepted

## Context

主窗口已有来源切换，但 Jenkins 只有表格。用户希望 Jenkins 也能像 Nacos 一样用卡片浏览构建任务，并且卡片相关的表现（列数、密度、名称字号、快捷键）与设置面板里已有的外观项对齐，而不是另起一套配置。Nacos 卡片按服务分组、卡内列实例；Jenkins 没有实例概念，每个 Job 只保留最新构建快照，没有历史构建序列。

## Decision

1. `view_mode`、`card_columns`、`card_density`、`card_name_size`、`table_row_height`、`table_striped` 保持全局单份，两个通知源共用；切换视图对当前来源立即生效并重建主窗口内容。
2. Jenkins 卡片的分组键取 Job 全名的父路径（`folder/sub/job` → `folder/sub`），不使用构建参数里的 `PROJECT`（多数 Job 取不到，为空串）；顶层 Job 归入「未分组」。
3. 卡片按分组名排序，卡内 Job 沿用监控端既有顺序（`-timestamp, name`）。卡头显示 `N 个任务 · M 失败`，失败数用失败色。
4. 新增配置键 `jenkins_card_fields`，默认勾选构建号、分支、开始时间、用时、备注名、免打扰标记，结束时间默认关闭；外观页在 Nacos 字段组之外并列一组 Jenkins 字段复选框，「服务名字号」改称「名称字号」，恢复默认同时重置两组字段。
5. 卡片行单击打开该 Job 的最新构建页（快照 `url`），右键沿用既有菜单：打开构建、最近提交历史、免打扰、管理备注、刷新。
6. Jenkins 不做置顶；托盘弹窗不改卡片；本期不做 Jenkins 悬浮详情。
7. Jenkins 卡片渲染独立实现（`_build_jenkins_card_view` 等），不改动 Nacos 卡片既有逻辑。状态栏文案抽成 `_render_jenkins_status`，表格与卡片共用。
8. 搜索同时匹配 Jenkins 的 Job 名、备注、项目与分支，表格与卡片一致。

## Considered Options

- 按构建参数 `project` 分组：参数并非必填，大量 Job 会落进空分组，分组不可靠。
- 按首段文件夹分组：卡片数量更少，但会掩盖多级文件夹的真实层级。
- 一张卡一个 Job、卡内列多次历史构建：需要新增构建历史采集与存储，超出本期范围。
- 抽出通用 CardView 供两个来源复用：长期更整洁，但要动已验证的 Nacos 卡片，回归风险高。
- 视图与卡片配置按来源拆分：设置项翻倍，与「与设置里相关的内容对齐」的诉求相反。

## Consequences

- `config.json` 新增 `jenkins_card_fields`，旧配置缺失时按默认补齐；`load_config` 与 `_default_config` 同步。
- 主题切换或视图切换触发的主窗口重建后，两个来源各自按当前 `view_mode` 重建容器。
- Jenkins 卡片复用滚轮接管逻辑，仅在指针位于卡片画布内时滚动。
- 「未分组」是展示层分组名，不是 Jenkins 概念；过滤规则变更导致 Job 集合变化时分组自动跟随。
