# 01: Jenkins 卡片改为一个 Job 一张卡片

**What to build:** 卡片视图下每个构建任务独占一张卡片，按托盘右键弹窗的顺序平铺；卡片内展示该任务的最新构建快照，字段仍由 `jenkins_card_fields` 驱动。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] 移除按父路径分组的逻辑（`_jenkins_group_jobs`，main.py:5364），卡片顺序直接使用 `jenkins_jobs` 顺序，即 `-timestamp, name`（最近构建倒序，未构建最后），与托盘弹窗（main.py:3146）一致
- [ ] 卡片标题改为 Job 名：勾选 `note` 时显示备注名，未勾选时显示 Job 原名最后一段；`dnd` 勾选时保留 `[勿扰]` 前缀（顺带修复 `note` 当前完全失效的问题）
- [ ] 卡片标题行 = 状态点 + Job 名，状态点颜色沿用 building/success/failure/未构建 四态
- [ ] 卡片内两行明细：第一行 `#构建号 · 分支`，第二行 `开始 · 结束 · 用时`；字段分别受 `build` / `branch` / `start` / `end` / `duration` 控制，某行为空时整行隐藏
- [ ] 保留 compact 行为：列宽不足 340px 时隐藏第二行（开始/结束/用时）
- [ ] 卡片小字副标题显示 Job 父路径（`folder/sub`）；顶层 Job 不显示副标题
- [ ] 删除 `JENKINS_UNGROUPED` 常量与「未分组」分组
- [ ] 整卡各区域单击打开该 Job 最新构建页；整卡右键打开该 Job 的既有菜单（打开构建、最近提交历史、免打扰、管理备注、刷新）
- [ ] 移除卡头组名与「N 个任务 · M 失败」汇总、卡内斑马纹
- [ ] 搜索过滤（Job 名、备注、项目、分支）在平铺后仍然生效，且同时作用于卡片与表格
- [ ] 空状态、连接失败、搜索无结果文案与状态栏 `_render_jenkins_status` 保持不变
- [ ] 列数（`card_columns` auto/1/2/3）、卡片最小宽度（`card_density`）、名称字号（`card_name_size`）继续共用，行为不变
- [ ] 新增或更新自动化测试覆盖平铺顺序、字段开关、空行隐藏、备注名开关

## Comments
