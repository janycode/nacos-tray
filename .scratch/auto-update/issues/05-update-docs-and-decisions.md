# 05: 更新操作与领域文档

**What to build:** 维护者和用户都能从仓库中查清发布流程、自动更新行为、首次手动升级限制、SmartScreen 提示与旧版恢复方法。

**Blocked by:** 04

**Status:** resolved

- [x] README 记录正式标签、Release 必需资产、版本一致性门禁和校验方式
- [x] README 说明启动与每日检查、稍后与跳过、更新重启和失败回滚行为
- [x] README 明确 `v2.2.0` 首次仍需手动升级，之后才可自动更新
- [x] README 说明未签名 exe 可能触发 SmartScreen，以及旧版备份的手动恢复步骤
- [x] AGENTS 记录更新模块、状态持久化和临时助手生命周期
- [x] GLOSSARY 增加“版本检查”“更新提示”“更新包”“更新助手”“旧版备份”等已确定术语
- [x] 新增 ADR，记录固定更新源、Release 资产契约、临时助手和回滚策略
- [x] 文档不宣称无重启更新、代码签名或自动启动健康检查

## Comments

Implemented on `feat/auto-update` and merged in integration commit `424e161`. ADR wording was corrected so automatic check failures are documented as About-page-only, not notifications. Full suite: 130 tests passing.