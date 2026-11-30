# 03: 启动与每日自动提示

**What to build:** 应用准备就绪后自动发现更新，并通过现有通知中心提示；用户可以立即更新、24 小时后提醒或跳过当前版本，旧版本继续正常工作。

**Blocked by:** 02

**Status:** resolved

- [x] 托盘与通知中心就绪后异步检查一次，不阻塞启动
- [x] 以最近一次成功检查为基准，24 小时内启动不重复请求，之后每 24 小时检查
- [x] 手动检查不受自动检查节奏限制
- [x] 发现更新后通过现有通知中心提示，并在“关于”页保留入口
- [x] 提示包含当前版本、最新版本和 Release 说明摘要
- [x] “稍后提醒”与直接关闭提示都在 24 小时后才再次提示
- [x] “跳过此版本”持续生效，直到出现更高的正式版本
- [x] 自动检查失败不弹错误、不改变当前版本，只在“关于”页显示
- [x] 同一时刻最多一个检查任务，重复触发不会并发请求
- [x] 测试覆盖 24 小时边界、稍后、跳过、关闭提示和更高版本重新提示

## Comments

Implemented on `feat/auto-update` and merged in integration commit `424e161`. Snooze resumes across restarts; native balloon timeout and custom-bubble close both count as snooze; reminder and automatic checks share a dedupe guard. Full suite: 130 tests passing.