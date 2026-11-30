# AGENTS.md

Windows 系统托盘通知工具（Tray Notify Tool），包含 Nacos 与 Jenkins 两个通知源。零外部 Python 依赖（纯标准库）。

## 运行

```bash
pythonw main.py          # 无控制台窗口
python main.py           # 调试模式
```

`start.bat` / `debug.bat` 在 PATH 或硬编码路径中查找 `pythonw.exe` / `python.exe`。

## 打包

本地打包仅供自测，用 PyInstaller CLI 即可：

```sh
# 带控制台；去掉 --console 或改用 --windowed 即为无控制台窗口
pyinstaller --onefile --console --name TrayNotify_v2.0 --add-data "nacos.ico;." main.py
# 命令窗内运行(带日志)
.\dist\TrayNotify_v2.0.exe
```

产物名与当前版本无关，可随意命名。仓库根目录的 `*.spec` 是历史遗留配置，名称同样与版本无关，正式发布不使用。

正式 Release 资产只由 `.github/workflows/release.yml` 按标签生成：`TrayNotify_<tag>.exe` 与 `SHA256SUMS.txt`。

## 架构

| 文件 | 职责 |
|---|---|
| `main.py` | 入口。`TrayNotifyApp` 编排两个通知源、主窗口来源切换、托盘、设置与通知中心。内联定义了 `SettingsDialog`（tkinter）和 `ServiceListPopup`。 |
| `nacos_client.py` | Nacos **v3** Open API 客户端（`/v3/...`）。仅用 `urllib`。支持服务端 `/v3/admin` 与 Nacos 3 控制台 `/v3/console` 自动回退；测试连接会实际读取服务列表。token 生命周期 20 分钟，硬编码于 line 47。403 时自动重登。 |
| `jenkins_client.py` | Jenkins REST 客户端（Basic Auth）。递归展开文件夹/多分支，读取 `lastBuild` 与 `changeSet`，筛选有效提交。 |
| `jenkins_monitor.py` | Jenkins 独立轮询线程：基线、构建开始/结束事件、提交去重、连接失败降级，状态写 `jenkins_state.json`。 |
| `notifier.py` | 通知中心与三种自绘气泡（卡片浮窗、强调渐变、极简横幅）；默认样式走系统托盘气泡。跟随主题语义色。 |
| `update_check.py` | 查询官方仓库 `janycode/nacos-tray` 的 Release 列表，按语义版本取最高正式版本：草稿/预发布/缺资产/非 HTTPS 一律不可更新。仅 `urllib`，读系统代理。 |
| `update_prompt.py` | 自动检查节奏（以上次成功为基准 24 小时）、提示抑制（稍后 24 小时 / 跳过当前版本）与安装入口。状态写 `update_state.json`。 |
| `update_download.py` | 后台线程下载 `TrayNotify_<tag>.exe` 与 `SHA256SUMS.txt`，流式计算 SHA256 比对；任何失败删除临时目录，不碰当前 exe。 |
| `update_install.py` | 安装门禁（源码模式不替换）、5 秒可取消倒计时、生成隐藏 PowerShell 临时助手完成备份/替换/回滚/重启。 |
| `tray.py` | Win32 API 实现系统托盘。**隐藏窗口 + 守护线程 `GetMessageW` 消息循环。** |
| `tray_v2.py` | Win32 API 实现系统托盘。**用 tkinter 主窗口的 `winfo_id()` 作 hwnd + `PeekMessageW` 由 `tkinter.after()` 轮询。** |
| `theme.py` | 主题模块。9 套亮暗配色预设（默认岛仔风）、自定义配色派生、系统明暗检测（每 5 秒读注册表）、ttk 样式、DWM 暗色标题栏与浮层毛玻璃、外观骨架 token 与补间动画。 |
| `config.py` | 读写 `.tray-notify/config.json`、`notes.json`、`dnd.json`、`jenkins_state.json`，并定义 `UPDATE_STATE_FILE` / `UPDATE_ERROR_FILE` 路径。管理 `HKCU\...\Run` 开机自启（键名 `TrayNotify`）。旧 `.nacos-tray` 自动迁移。 |
| `settings_gui.ps1` | 设置对话框（PowerShell Windows Forms）。子进程启动。 |
| `notes_gui.ps1` | IP 备注管理（PowerShell Windows Forms）。子进程启动。 |
| `settings.py` | 备选 tkinter 设置窗口。**`main.py` 未使用它**（内联了自己的 `SettingsDialog`）。 |

## 关键细节

- **入口选择**: `main.py` 优先 `from tray_v2 import ...`，失败则回退 `from tray import ...`。
- **字符串风格**: `main.py` 刻意用 `+` 拼接和 `chr(10)` 换行（避免特定构建环境下 f-string 解析问题）。`nacos_client.py` 不在此限制内，使用 f-string。
- **Token 过期**: 硬编码 20 分钟（`nacos_client.py:47`），默认 `login_interval` 30 分钟。实际重登由 token 过期触发，而非间隔到期。
- **菜单回调 lambda**: `lambda s=inst: ...` 默认参数捕获模式避免闭包晚绑定问题。
- **线程安全**: `tray.py` 在守护线程中运行消息循环；Nacos 与 Jenkins 各自独立轮询线程，UI 更新通过 `root.after` 回主线程。
- **配置分区**: `config.json` 内 `nacos` / `jenkins` / `notify` 子对象；备注与免打扰按 `nacos` / `jenkins` 命名空间存储。
- **视图模式**: `view_mode` 为 Nacos 与 Jenkins 共用；两者各自实现表格/卡片渲染（Jenkins 卡片一个 Job 一张，顺序同托盘弹窗，配置键 `jenkins_card_fields`）。
- **`data/` 目录**: 旧版遗留；当前配置位于 `.tray-notify`。
- **更新接入点**: 启动时 `_start_update_timers()` 同时恢复自动检查（3 秒后按 `last_success_at` 排程，到期才走 `start_update_check(manual=False)`）与稍后提醒（按持久化的 `snooze_until` 排程）；提醒到期若没有可用缓存结果会补查一次，不受 24 小时限制。手动检查在「关于」页，两者共用 `begin_check()`，同一时刻最多一个任务。失败不推进基准时间，后台线程无法回主线程时只调 `abort_check()`。主窗口显示时走 `_prompt_update_on_show()`：有可用缓存结果就提示，完全没有缓存才异步补查一次（不受 24 小时节奏限制）；`_prompt_update()` 统一决定形态——主窗口可见时用 `UpdateDialog` 弹窗，隐藏时走通知气泡，同一版本短时间内只提示一次。
- **更新状态文件**: `.tray-notify/update_state.json`（`last_success_at` / `snooze_until` / `skipped_version`）；`.tray-notify/update-error.json` 由助手写入、旧版启动时 `_report_failed_update()` 读取并删除，只提示一次。
- **临时助手生命周期**: 倒计时到期写脚本到 `%TEMP%\TrayNotifyAssistant-*`，用 PowerShell 参数列表（隐藏窗口、无 shell）启动；等待主进程退出 → 备份 `<当前exe>.bak` → 复制到 `.pending` 再覆盖 → 启动新版 → 自删脚本与临时目录。失败则回滚备份、写错误文件、重启旧版后自删，不常驻。
- **源码模式**: `sys.frozen` 为假时 `current_executable()` 返回空串，`install_block_reason()` 直接拒绝，只允许检查版本。
- **测试**: `python -m unittest -v`（标准库 unittest，无 lint）；推送版本标签时 `release.yml` 先跑测试再跑 `release_contract.py check` 门禁。
- **主题**: 配置项 `theme_mode` / `theme_preset` / `theme_custom` / `theme_custom_accent`；`COLORS` 是运行时可变字典，切换主题会重建主窗口内容并重开已打开的子窗口，设置窗口原地重建。

## 构建/调试脚本

`_write_main.py` / `_write_cs.py` / `_write_tray.py` / `_update_nacos.py` / `_update_tray.py` / `_fix.py` / `_fix2.py` 是代码生成和修补脚本（通过字符串拼接生成源文件）。不属于应用本身 — 仅在需要重新生成时运行。

## Agent skills

### Issue tracker

Issues and specs live as local markdown files under `.scratch/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Five canonical roles, default strings, recorded as `Status:` lines. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
