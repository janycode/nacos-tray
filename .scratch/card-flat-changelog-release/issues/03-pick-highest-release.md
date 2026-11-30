# 03: 客户端按语义版本取最高正式版本

**What to build:** 版本检查改为从官方仓库的 Release 列表中筛出正式版本并取语义版本最高者，不再依赖 GitHub 的 latest 标记，避免补发旧版本永久遮蔽新版。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] `update_check.py` 的端点由 `/releases/latest` 改为 `/releases?per_page=100`
- [ ] `build_release_request` 指向新端点，保留 User-Agent 与 GitHub API 头
- [ ] `fetch_latest_release` 改为返回 Release 列表（重命名为 `fetch_releases`）
- [ ] `evaluate_release` 改为 `evaluate_releases(payload, current_version, checked_at=None)`：遍历列表，跳过 `draft` 与 `prerelease`，解析 `vMAJOR.MINOR.PATCH`，取版本最高者
- [ ] 列表为空、或没有任何可解析的正式版本时返回 `STATUS_NOT_UPDATABLE`，文案说明原因
- [ ] 最高版本等于或低于当前版本时返回 `STATUS_UP_TO_DATE`
- [ ] 资产契约（`TrayNotify_<tag>.exe` + `SHA256SUMS.txt`）、HTTPS 校验、摘要提炼逻辑保持不变
- [ ] `REASON_DRAFT` / `REASON_PRERELEASE` 保留，用于描述被跳过的条目
- [ ] `check_for_update` 的错误分支（404/403/网络/超时/解析）保持不变，404 文案改为「未找到官方 Release」
- [ ] 更新 `test_update_check.py`、`test_update_download.py`、`test_update_install.py`、`test_update_prompt.py`、`test_update_runtime.py` 中对 `evaluate_release` 的调用
- [ ] 新增测试：列表中同时存在高版本草稿、预发布与低版本正式版本时，只选最高正式版本；补发旧版本不会遮蔽更高版本

## Comments

实现在 `impl/03`（`4155514`），合并于 `2133f10`。`evaluate_release` → `evaluate_releases`（遍历列表、跳过草稿/预发布/无法解析的标签、按 semver 取最高），`fetch_latest_release` → `fetch_releases`，`RELEASES_LATEST_API` → `RELEASES_API`（`/releases?per_page=100`）；新增 `_no_candidate_result` 说明无可安装正式版本的原因。5 个测试文件同步更新，`test_update_check.py` 新增 `HighestReleaseSelectionTests`（8 个）。合并后全量 160 个测试通过。
