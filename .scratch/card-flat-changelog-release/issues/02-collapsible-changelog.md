# 02: 关于页更新记录改为默认只展开最新版本

**What to build:** 设置 → 关于 → 更新记录中，`CHANGELOG` 第一条默认展开，其余条目折叠，点击条目头部切换展开/折叠。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] `_build_about_page`（main.py:1223）的平铺循环改为逐条渲染可折叠块，数据源仍为 `main.py` 的 `CHANGELOG` 字面量
- [ ] 每条头部显示 `▼ v2.2.0  TrayNotify_v2.2.0.exe  ·  6 条`（展开态用 ▼，折叠态用 ▶），点击头部整行切换
- [ ] 仅第一条默认展开，其余 11 条默认折叠
- [ ] 独立切换，不互斥：可同时展开多条
- [ ] 折叠状态不写入配置、不持久化；`SettingsDialog._build` 重建（主题切换或重开设置）后重置为「只展开第一条」
- [ ] 展开箭头与条数使用 `text_secondary`，版本号使用 `text_primary` 加粗，与现有关于页视觉一致
- [ ] 折叠后 `inner` 的 `Configure` 回调仍能正确更新 `scrollregion`，滚动条行为不变
- [ ] 关于页既有的更新区（检查更新、状态、操作按钮）与基本信息区不受影响

## Comments

实现在 `impl/02`（`ff31232` + 清理提交 `59d9b68`），合并于 `004e813`。新增 `changelog_default_open` / `changelog_toggle` 两个纯函数与 `SettingsDialog._build_changelog_entry` / `_apply_changelog_state` / `_toggle_changelog` / `_reset_changelog_state`；展开集合存 `self._changelog_open`，`_build` 经 `_reset_changelog_state` 重置。新增 `test_changelog_collapse.py`（10 个测试）。合并后全量 152 个测试通过。
