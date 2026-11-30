# 01: 发布契约与版本门禁

**What to build:** 推送 `v2.2.0` 时，CI 先验证测试与版本一致性，再发布包含严格命名 exe 和 SHA256 校验文件的稳定 Release；任何门禁失败都不会产生可更新的发布。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] 程序版本规范为 `v2.2.0`，更新记录首项与标签一致
- [x] CI 在构建前运行现有单元测试，测试失败则停止
- [x] CI 拒绝标签与程序版本不一致的发布
- [x] Release 上传 `TrayNotify_v2.2.0.exe` 和 `SHA256SUMS.txt`
- [x] 校验文件包含版本化 exe 的 SHA256，并可被独立复核
- [x] Release 标题和说明继续由当前标签与内嵌更新记录生成
- [x] 缺少任一必需资产或版本门禁失败时，不创建稳定 Release

## Comments

Implemented on `feat/auto-update` and merged in integration commit `424e161`. Release tests now derive the tag from `APP_VERSION`, so future patch releases do not fail the gate. Full suite: 130 tests passing.