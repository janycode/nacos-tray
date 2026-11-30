# 04: 发布流水线加固

**What to build:** 为 `.github/workflows/release.yml` 增加 PR 门禁、手动重跑与构建产物冒烟测试，并把标签传参与临时文件卫生修好，使「推标签 → 稳定 Release」在真实环境可验证。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] `on:` 增加 `pull_request` 与 `workflow_dispatch`；`workflow_dispatch` 提供可选输入 `tag`
- [ ] `actions/checkout@v4` 的 `ref` 取 `${{ inputs.tag || github.ref }}`，使手动重跑能检出指定标签
- [ ] 新增环境变量 `RELEASE_TAG`，取 `${{ inputs.tag || github.ref_name }}`；所有 pwsh 步骤改用 `$env:RELEASE_TAG`，不再把 `${{ github.ref_name }}` 插值进脚本体
- [ ] 契约门禁分两种：标签事件（push 或带 tag 的 dispatch）跑 `release_contract.py check --tag "$RELEASE_TAG"`；PR 跑 `release_contract.py check-version`
- [ ] `release_contract.py` 新增 `check-version` 子命令：校验 `APP_VERSION` 与 `CHANGELOG` 首项的版本号、exe 名一致，不要求标签
- [ ] 构建、SHA256 生成与复核、发布步骤仅在标签事件（push 或带 tag 的 dispatch）执行；PR 只跑单元测试与 `check-version`
- [ ] 新增冒烟步骤：用 PowerShell 启动 `dist/TrayNotify_<tag>.exe`，10 秒后结束进程；若进程提前退出则 `throw`，发布中止
- [ ] 发布步骤保持「先草稿、资产上传成功后再 `--draft=false --latest`」的既有顺序，以及 `--clobber` 复用草稿的补救路径
- [ ] `release-notes.md` 加入 `.gitignore`
- [ ] 保持 PyInstaller 固定版本 `6.21.0` 不变
- [ ] 本地验证：`release_contract.py check --tag v2.2.0`、`check-version`、`sha256`、`verify` 全部通过；`python -m unittest -v` 通过

## Comments

实现在 `impl/04`（`6979e16`），合并于 `85a2d9b`。工作流新增 `pull_request` 与 `workflow_dispatch`（可选 `tag` 输入），checkout 用 `inputs.tag || github.ref`；`env.RELEASE_TAG` / `env.IS_TAG_RELEASE` 控制门禁分支与发布步骤；标签事件跑 `check --tag`，其余跑新增的 `check-version`。发布前新增冒烟步骤（`Start-Process -PassThru` 监测 10 秒存活）。`release_contract.py` 抽出 `check_changelog_entry`，新增 `check_app_version_contract` / `check_version_release` 与 `check-version` 子命令。`release-notes.md` 已 gitignore。合并后全量 152 个测试通过，`check --tag v2.2.0` / `check-version` / `sha256` + `verify` 均 rc=0。
