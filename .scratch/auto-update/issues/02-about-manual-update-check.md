# 02: 关于页手动检查更新

**What to build:** 用户可在“关于”页手动检查最新稳定版本，看到当前版本、最新版本、Release 说明摘要和最近检查结果；此票只发现并展示更新，不下载或替换。

**Blocked by:** 01

**Status:** resolved

- [x] “关于”页提供始终可用的“检查更新”按钮，不受 24 小时自动检查限制
- [x] 固定使用官方仓库的最新稳定 Release，按语义版本比较，不提示同版本或降级
- [x] 草稿、预发布和缺少版本号或必需资产的 Release 不视为可用更新
- [x] 检查请求自动使用 Windows 系统代理，失败时显示可理解的错误且不影响应用
- [x] 可用更新展示当前版本、最新版本和 Release 说明摘要
- [x] 最近一次检查时间和结果在不重启时可见
- [x] 源码运行模式也能检查并展示版本信息
- [x] 测试覆盖最新版、已是最新版、版本非法、预发布、资产缺失和网络失败

## Comments

Implemented on `feat/auto-update` and merged in integration commit `424e161`. Manual checks run off the UI thread and share the strict Release/asset contract. Full suite: 130 tests passing.