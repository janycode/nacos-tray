# 05: 领域术语、ADR 与说明文档同步

**What to build:** 把 Jenkins 卡片平铺与「客户端取最高正式版本」两处决策写入领域文档，并修正打包说明里会误导出非契约资产名的段落。

**Blocked by:** 01, 03

**Status:** resolved

- [ ] `GLOSSARY.md` 重写「Jenkins 卡片」：卡片视图下对应一个构建任务的一张卡片，卡内展示该任务的最新构建快照；`_Avoid_` 改为「任务卡片、Job 卡片、分组卡片」
- [ ] `GLOSSARY.md` 删除「未分组」词条
- [ ] `GLOSSARY.md` 新增「更新记录」：应用内展示的历次正式版本变更条目，数据源为程序内嵌的版本记录，最新一条即当前版本；`_Avoid_` 为「更新日志、changelog、发行说明」
- [ ] `docs/adr/0011-jenkins-card-view.md` 改写为平铺方案（一个 Job 一张卡、排序与托盘弹窗一致、顶层 Job 无副标题），并注明它替代了原分组方案与「未分组」概念
- [ ] 新增 `docs/adr/0013-pick-highest-release.md`：客户端从 Release 列表取语义版本最高的正式版本，不依赖 GitHub 的 latest 标记；记录补发旧版本遮蔽新版这一被否决方案的回归原因
- [ ] `README.md` 更新 Jenkins 卡片视图描述与「关于 → 更新记录」的折叠交互
- [ ] `README.md` 更新发布流程：PR 门禁、`workflow_dispatch` 手动重跑、构建冒烟、客户端取最高正式版本
- [ ] `AGENTS.md` 修正打包段：移除 `NacosTray.sed` / `_make.sed` / `Launcher.cs` / `output/` 等不存在的文件引用，明确本地打包名与版本无关、正式发布只由工作流按标签产出 `TrayNotify_<tag>.exe`
- [ ] 更新 `CHANGELOG` 首条（v2.2.0），加入本次三项改动

## Comments

GLOSSARY 与 ADR 部分在设计阶段完成（`7824134`）：重写「Jenkins 卡片」、删「未分组」、新增「更新记录」；改写 ADR 0011；新增 ADR 0013。

其余三项实现在 `impl/05`（`6a5e48f` + `36e4248`），合并于 `260497c`：README 更新卡片视图、更新记录交互、自动发布（触发方式表、契约、门禁五步、手动重跑）与构建章节；AGENTS.md 删除 IExpress/SED/Launcher.cs 段并改为 CLI 打包说明；`CHANGELOG` 的 v2.2.0 追加三条并修正旧条目与平铺方案的一致性。合并后 174 个测试通过，两条契约命令 rc=0。
