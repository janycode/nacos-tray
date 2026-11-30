# 04: 下载、校验、替换、重启与回滚

**What to build:** 用户确认更新后，应用下载并校验新 exe，随后在可取消倒计时结束时退出，由临时助手替换旧版并启动新版；失败时恢复旧版，配置和历史数据保持不动。

**Blocked by:** 03

**Status:** resolved

- [x] 仅下载与最新版本严格匹配的 exe 和校验文件，下载期间应用仍可监控和通知
- [x] “关于”页显示下载进度，下载或校验失败时保留当前版本并报告原因
- [x] SHA256 不匹配、文件截断或校验文件缺失时绝不替换
- [x] 校验成功后显示 5 秒倒计时，用户可取消
- [x] 倒计时结束先正常退出应用，再由隐藏临时助手等待进程退出
- [x] 助手备份旧 exe、替换为新版、启动新版，并在成功后清理临时文件
- [x] 替换失败时自动恢复旧版，旧版备份继续保留供手动恢复
- [x] 升级过程不修改 exe 同级的配置、备注、免打扰和 Jenkins 状态
- [x] 源码运行模式即使发现更新也不执行下载替换
- [x] 助手调用不拼接未经转义的用户路径，不留下常驻进程或服务
- [x] 自动化测试覆盖校验失败、下载中断、取消倒计时、替换失败回滚和源码模式禁用

## Comments

Implemented on `feat/auto-update` and merged in integration commit `424e161`. The PowerShell assistant is exercised on Windows for both replacement and rollback; download paths validate version and reject path separators. Full suite: 130 tests passing.