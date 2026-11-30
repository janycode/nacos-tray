"""update_install.py - 校验通过后的倒计时、退出与临时助手替换

下载与 SHA256 校验由 ``update_download`` 完成；本模块负责：

- 发布版 / 源码模式与安全下载地址的安装前门禁；
- 5 秒可取消倒计时；
- 生成隐藏 PowerShell 助手脚本，用参数列表启动，等待主进程退出后
  备份并替换当前 exe、启动新版；失败时回滚旧版并写入错误文件；
- 旧版启动时读取并消费 ``.tray-notify/update-error.json``。

助手不常驻、不注册服务，也不会拼接命令行字符串（全部使用参数列表与
``-LiteralPath``），因此路径含空格或特殊字符时仍安全。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import update_check
import update_download

COUNTDOWN_SECONDS = 5
ASSISTANT_TIMEOUT_SECONDS = 90
ASSISTANT_SCRIPT_NAME = "update_assistant.ps1"
ERROR_FILE_NAME = "update-error.json"
# 替换后先等一会再启动：杀软常扫描刚落盘的新 exe，而 onefile 偏要在这时解压 DLL
PRE_LAUNCH_DELAY_SECONDS = 3
# 启动后等待主窗口出现的窗口；超时需要重试，仍失败则回滚
LAUNCH_WINDOW_SECONDS = 15
LAUNCH_MAX_ATTEMPTS = 2

# 安装会话阶段
PHASE_IDLE = "idle"
PHASE_DOWNLOADING = "downloading"
PHASE_COUNTDOWN = "countdown"
PHASE_RESTARTING = "restarting"
PHASE_CANCELLED = "cancelled"
PHASE_FAILED = "failed"

# 安装失败原因
REASON_SOURCE_MODE = "source-mode"
REASON_NOT_AVAILABLE = "not-available"
REASON_MISSING_EXE = "missing-exe"
REASON_LAUNCH = "launch-failed"
REASON_INTERNAL = "internal"

_ASSISTANT_SCRIPT = r"""param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$TargetExe,
    [Parameter(Mandatory = $true)][string]$NewExe,
    [Parameter(Mandatory = $true)][string]$BackupExe,
    [Parameter(Mandatory = $true)][string]$ErrorFile,
    [string]$CleanupDir = "",
    [int]$TimeoutSeconds = 90,
    [int]$ParentProcessId = 0,
    [int]$PreLaunchDelaySeconds = 3,
    [int]$LaunchWindowSeconds = 15,
    [int]$LaunchMaxAttempts = 2,
    [switch]$SkipLaunch
)

$ErrorActionPreference = "Stop"

function Write-UpdateError {
    param([string]$Message, [string]$Reason = "replace-failed")
    try {
        $folder = [System.IO.Path]::GetDirectoryName($ErrorFile)
        if ($folder) {
            [System.IO.Directory]::CreateDirectory($folder) | Out-Null
        }
        $payload = [ordered]@{
            reason = $Reason
            message = $Message
            target = $TargetExe
            backup = $BackupExe
            at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
        }
        $payload | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ErrorFile -Encoding UTF8
    } catch {
    }
}

# 启动一次并等待主窗口出现。PyInstaller 引导失败会弹模态错误框（标题为 Error）、
# 进程不会退出，所以「进程是否退出」判断不出来，必须看应用自己的主窗口。
# ---------- 诊断日志 ----------
# 每次更新都留一行记录，失败时用来定位（默认在 .tray-notify/update-assistant.log）。
$script:AssistantLog = Join-Path ([System.IO.Path]::GetDirectoryName($ErrorFile)) "update-assistant.log"

function Write-AssistantLog {
    param([string]$Message)
    try {
        $folder = [System.IO.Path]::GetDirectoryName($ErrorFile)
        if ($folder) {
            [System.IO.Directory]::CreateDirectory($folder) | Out-Null
        }
        $self = [System.Diagnostics.Process]::GetCurrentProcess()
        $parent = (Get-CimInstance Win32_Process -Filter ("ProcessId=" + $self.Id) -ErrorAction SilentlyContinue).ParentProcessId
        $line = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + " [assistantPid=" + $self.Id + " parentPid=" + $parent + "] " + $Message
        Add-Content -LiteralPath $script:AssistantLog -Value $line -Encoding UTF8
    } catch {
    }
}

function Wait-ForProcessGone {
    param([int]$Id, [int]$Seconds)
    if ($Id -le 0) { return }
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $running = Get-Process -Id $Id -ErrorAction SilentlyContinue
        if ($null -eq $running) { return }
        Start-Sleep -Milliseconds 200
    }
}

# 清掉超过 1 小时的残留解压目录：它们来自被强杀的进程，既占空间也可能干扰新版
function Remove-StaleMeiDirs {
    try {
        $deadline = (Get-Date).AddHours(-1)
        $stale = @(Get-ChildItem -Path $env:TEMP -Directory -Filter "_MEI*" -ErrorAction SilentlyContinue |
                   Where-Object { $_.LastWriteTime -lt $deadline })
        foreach ($d in $stale) {
            Remove-Item -LiteralPath $d.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($stale.Count -gt 0) {
            Write-AssistantLog ("removed stale _MEI dirs: " + $stale.Count)
        }
    } catch {
    }
}

function Get-MeiState {
    $result = @()
    try {
        $dirs = @(Get-ChildItem -Path $env:TEMP -Directory -Filter "_MEI*" -ErrorAction SilentlyContinue)
        foreach ($d in $dirs) {
            $count = @(Get-ChildItem -LiteralPath $d.FullName -File -ErrorAction SilentlyContinue).Count
            $dll = Test-Path -LiteralPath (Join-Path $d.FullName "python312.dll")
            $result += ($d.Name + "(files=" + $count + ",pydll=" + $dll + ")")
        }
    } catch {
    }
    if ($result.Count -eq 0) { return "<none>" }
    return ($result -join " ")
}

function Start-TargetAppOnce {
    try {
        $folder = [System.IO.Path]::GetDirectoryName($TargetExe)
        $process = Start-Process -FilePath $TargetExe -WorkingDirectory $folder -PassThru
    } catch {
        Write-AssistantLog ("launch threw: " + $_.Exception.Message)
        return $false
    }
    Write-AssistantLog ("launched pid=" + $process.Id + " mei=" + (Get-MeiState))
    $deadline = (Get-Date).AddSeconds($LaunchWindowSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($process.HasExited) { return $false }
        $window = Get-Process -ErrorAction SilentlyContinue |
                  Where-Object { $_.MainWindowTitle -like 'Tray Notify Tool*' } |
                  Select-Object -First 1
        if ($window) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

# 返回 $true 表示启动成功；$SkipLaunch 时直接返回成功。
function Start-TargetApp {
    if ($SkipLaunch) { return $true }
    if ($PreLaunchDelaySeconds -gt 0) {
        Start-Sleep -Seconds $PreLaunchDelaySeconds
    }
    for ($attempt = 1; $attempt -le $LaunchMaxAttempts; $attempt++) {
        if (Start-TargetAppOnce) {
            Write-AssistantLog ("launch ok attempt=" + $attempt + " mei=" + (Get-MeiState))
            return $true
        }
        if ($attempt -lt $LaunchMaxAttempts) {
            Start-Sleep -Seconds ([Math]::Min($LaunchWindowSeconds, 3))
        }
    }
    Write-AssistantLog ("launch failed mei=" + (Get-MeiState))
    return $false
}

function Copy-WithRetry {
    param([string]$Source, [string]$Destination, [int]$Seconds)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ($true) {
        try {
            Copy-Item -LiteralPath $Source -Destination $Destination -Force
            return
        } catch {
            if ((Get-Date) -ge $deadline) { throw }
            Start-Sleep -Milliseconds 400
        }
    }
}

function Remove-AssistantFiles {
    $folder = $PSScriptRoot
    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
    if ($folder -and (Test-Path -LiteralPath $folder)) {
        Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-AssistantLog ("start target=" + $TargetExe + " new=" + $NewExe + " mei=" + (Get-MeiState))

# 等待应用退出。PyInstaller onefile 的引导父进程可能比子进程晚退出，
# 因此退出之后仍对文件锁做重试，绝不只等一次 PID 就立即替换。
# ParentProcessId 是打包后应用自己的引导进程，等它退出才说明旧的 _MEI 解压目录
# 已经清理完毕，避免与新版启动形成竞争。
Wait-ForProcessGone -Id $ProcessId -Seconds $TimeoutSeconds
if ($ParentProcessId -gt 0 -and $ParentProcessId -ne $ProcessId) {
    Wait-ForProcessGone -Id $ParentProcessId -Seconds ([Math]::Min($TimeoutSeconds, 10))
}
Write-AssistantLog ("old process gone app=" + $ProcessId + " boot=" + $ParentProcessId + " mei=" + (Get-MeiState))

$pending = $TargetExe + ".pending"
$hasBackup = $false
$failure = ""

try {
    if (-not (Test-Path -LiteralPath $TargetExe)) {
        throw "当前程序不存在：" + $TargetExe
    }
    Copy-WithRetry -Source $TargetExe -Destination $BackupExe -Seconds $TimeoutSeconds
    $hasBackup = $true
    if (-not (Test-Path -LiteralPath $NewExe)) {
        throw "新版文件不存在：" + $NewExe
    }
    # 先删旧文件再放新文件，避免就地覆盖一个刚执行过的镜像；旧文件被占用
    # 删不掉时退回「复制到 .pending 再覆盖」，保证更新仍然可行。
    try {
        Remove-Item -LiteralPath $TargetExe -Force -ErrorAction Stop
        Copy-WithRetry -Source $NewExe -Destination $TargetExe -Seconds $TimeoutSeconds
    } catch {
        Copy-WithRetry -Source $NewExe -Destination $pending -Seconds $TimeoutSeconds
        $moveDeadline = (Get-Date).AddSeconds($TimeoutSeconds)
        while ($true) {
            try {
                Move-Item -LiteralPath $pending -Destination $TargetExe -Force
                break
            } catch {
                if ((Get-Date) -ge $moveDeadline) { throw }
                Start-Sleep -Milliseconds 400
            }
        }
    }
} catch {
    $failure = $_.Exception.Message
    if (Test-Path -LiteralPath $pending) {
        Remove-Item -LiteralPath $pending -Force -ErrorAction SilentlyContinue
    }
    if ($hasBackup) {
        try {
            Copy-WithRetry -Source $BackupExe -Destination $TargetExe -Seconds 10
        } catch {
        }
    }
    Write-UpdateError -Message $failure
    Start-TargetApp
    if ($CleanupDir -and (Test-Path -LiteralPath $CleanupDir)) {
        Remove-Item -LiteralPath $CleanupDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-AssistantFiles
    exit 1
}

if (Test-Path -LiteralPath $pending) {
    Remove-Item -LiteralPath $pending -Force -ErrorAction SilentlyContinue
}
if ($CleanupDir -and (Test-Path -LiteralPath $CleanupDir)) {
    Remove-Item -LiteralPath $CleanupDir -Recurse -Force -ErrorAction SilentlyContinue
}

Remove-StaleMeiDirs
if (-not (Start-TargetApp)) {
    $failure = "新版启动后主窗口未出现，重试 " + $LaunchMaxAttempts + " 次仍未启动。"
    if ($hasBackup -and (Test-Path -LiteralPath $BackupExe)) {
        try {
            Copy-WithRetry -Source $BackupExe -Destination $TargetExe -Seconds 10
            $failure += " 已恢复旧版。"
        } catch {
            $failure += " 恢复旧版失败：" + $_.Exception.Message
        }
    } else {
        $failure += " 没有可用的旧版备份，未做恢复。"
    }
    Write-UpdateError -Message $failure -Reason "launch-failed"
    Write-AssistantLog ("rollback: " + $failure)
    try {
        $folder = [System.IO.Path]::GetDirectoryName($TargetExe)
        Start-Process -FilePath $TargetExe -WorkingDirectory $folder | Out-Null
    } catch {
    }
    Remove-AssistantFiles
    exit 1
}

# 新版已确认启动，旧包离场
if ($hasBackup -and (Test-Path -LiteralPath $BackupExe)) {
    Remove-Item -LiteralPath $BackupExe -Force -ErrorAction SilentlyContinue
}

Remove-AssistantFiles
exit 0
"""


class InstallCountdown(object):
    """基于可注入时钟的倒计时；取消后永不到期。"""

    def __init__(self, seconds=COUNTDOWN_SECONDS, clock=None):
        self._clock = clock or time.monotonic
        self._deadline = self._clock() + float(seconds)
        self.cancelled = False

    def remaining(self):
        if self.cancelled:
            return 0.0
        return max(self._deadline - self._clock(), 0.0)

    def expired(self):
        return (not self.cancelled) and self._clock() >= self._deadline

    def cancel(self):
        self.cancelled = True


class InstallSnapshot(object):
    """一次安装会话的可轮询状态，供关于页与下一票复用。"""

    def __init__(self, phase, downloaded=0, total=0, error="", reason="",
                 version="", remaining=0.0, directory=""):
        self.phase = phase
        self.downloaded = int(downloaded or 0)
        self.total = int(total or 0)
        self.error = error or ""
        self.reason = reason or ""
        self.version = version or ""
        self.remaining = float(remaining or 0.0)
        self.directory = directory or ""

    @property
    def active(self):
        return self.phase in (PHASE_DOWNLOADING, PHASE_COUNTDOWN)

    @property
    def ratio(self):
        if self.phase in (PHASE_COUNTDOWN, PHASE_RESTARTING):
            return 1.0
        if self.total <= 0:
            return 0.0
        return min(float(self.downloaded) / float(self.total), 1.0)


def current_executable(executable=None, frozen=None):
    """发布版返回当前 exe 绝对路径；源码模式返回空串。"""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return ""
    if executable is None:
        executable = sys.executable
    return os.path.abspath(str(executable))


def backup_path_for(exe_path):
    """旧版备份固定为 ``<当前 exe>.bak``，下一次更新覆盖。"""
    return str(exe_path) + ".bak"


def install_block_reason(result, frozen=None, current_exe=None):
    """返回 ``(原因, 说明)``；空原因表示允许下载并替换。"""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return (REASON_SOURCE_MODE,
                "源码运行模式仅检查版本，不会下载或替换程序。"
                "请使用发布版 exe 完成更新。")
    if result is None or not getattr(result, "available", False):
        return REASON_NOT_AVAILABLE, "当前没有可下载的更新。"
    asset_url = update_check.secure_download_url(
        getattr(result, "asset_url", ""))
    checksums_url = update_check.secure_download_url(
        getattr(result, "checksums_url", ""))
    if not asset_url or not checksums_url:
        return (update_download.REASON_UNSAFE_URL,
                "下载地址缺失或不是 HTTPS，已拒绝本次更新。")
    if not current_exe or not os.path.isfile(str(current_exe)):
        return REASON_MISSING_EXE, "找不到当前程序文件，无法自动更新。"
    return "", ""


def write_assistant_script(directory=None):
    """把助手脚本写入独立临时目录，返回脚本路径。"""
    if directory is None:
        directory = tempfile.mkdtemp(prefix="TrayNotifyAssistant-")
    else:
        directory = str(directory)
        os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, ASSISTANT_SCRIPT_NAME)
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as handle:
        handle.write(_ASSISTANT_SCRIPT)
    return path


def build_assistant_arguments(process_id, target_exe, new_exe, backup_exe,
                              error_file, cleanup_dir="",
                              timeout_seconds=ASSISTANT_TIMEOUT_SECONDS,
                              parent_process_id=0,
                              pre_launch_delay_seconds=PRE_LAUNCH_DELAY_SECONDS,
                              launch_window_seconds=LAUNCH_WINDOW_SECONDS,
                              launch_max_attempts=LAUNCH_MAX_ATTEMPTS,
                              skip_launch=False):
    """构造 PowerShell 参数列表；调用方始终以列表传参，不拼接命令行。"""
    arguments = [
        "-ProcessId", str(int(process_id)),
        "-TargetExe", os.path.abspath(str(target_exe)),
        "-NewExe", os.path.abspath(str(new_exe)),
        "-BackupExe", os.path.abspath(str(backup_exe)),
        "-ErrorFile", os.path.abspath(str(error_file)),
        "-TimeoutSeconds", str(int(timeout_seconds)),
        "-ParentProcessId", str(int(parent_process_id or 0)),
        "-PreLaunchDelaySeconds", str(int(pre_launch_delay_seconds)),
        "-LaunchWindowSeconds", str(int(launch_window_seconds)),
        "-LaunchMaxAttempts", str(int(launch_max_attempts)),
    ]
    if cleanup_dir:
        arguments.extend(
            ["-CleanupDir", os.path.abspath(str(cleanup_dir))])
    if skip_launch:
        arguments.append("-SkipLaunch")
    return arguments


def build_assistant_command(script_path, arguments):
    """powershell.exe 的完整参数列表；隐藏窗口、无交互。"""
    executable = shutil.which("powershell.exe") or "powershell.exe"
    command = [
        executable,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy", "Bypass",
        "-WindowStyle", "Hidden",
        "-File", os.path.abspath(str(script_path)),
    ]
    command.extend(str(item) for item in arguments)
    return command


def launch_assistant(command, runner=None):
    """用参数列表启动隐藏助手；不使用 shell，也不写字符串命令。"""
    kwargs = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0)
    runner = runner or subprocess.Popen
    return runner(command, **kwargs)


def consume_install_error(path):
    """读取并删除一次性的替换失败文件；没有文件时返回 None。"""
    path = str(path)
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    text = raw.strip()
    if not text:
        return {"reason": "replace-failed",
                "message": "更新助手未提供失败原因。"}
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return {"reason": "replace-failed", "message": text[:500]}
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        message = "更新助手未提供失败原因。"
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason:
        reason = "replace-failed"
    return {
        "reason": reason,
        "message": message.strip(),
        "at": payload.get("at") if isinstance(payload.get("at"), str) else "",
    }


class UpdateInstallManager(object):
    """一次更新的下载、倒计时与替换助手协调者。

    所有外部动作都可注入（下载任务工厂、启动器、时钟、进程号），
    因此可以在没有 Tk 和真实网络的单元测试中验证状态机。
    """

    def __init__(self, result, current_exe, error_file,
                 download_directory=None, download_factory=None,
                 launcher=None, process_id=None, clock=None,
                 countdown_seconds=COUNTDOWN_SECONDS, frozen=None,
                 assistant_directory=None, parent_process_id=0):
        self.result = result
        self.current_exe = os.path.abspath(str(current_exe)) if current_exe else ""
        self.error_file = str(error_file)
        self.download_directory = download_directory
        self._download_factory = download_factory
        self._launcher = launcher or launch_assistant
        self._process_id = os.getpid() if process_id is None else int(process_id)
        self._parent_process_id = int(parent_process_id or 0)
        self._clock = clock or time.monotonic
        self._countdown_seconds = float(countdown_seconds)
        self._assistant_directory = assistant_directory
        self._frozen = frozen
        self._task = None
        self._downloaded = None
        self._countdown = None
        self.phase = PHASE_IDLE
        self.error = ""
        self.reason = ""
        self.downloaded = 0
        self.total = 0

    # ---------- 状态 ----------

    @property
    def version(self):
        return getattr(self.result, "latest_version", "") or ""

    def snapshot(self):
        directory = ""
        if self._downloaded is not None:
            directory = getattr(self._downloaded, "directory", "") or ""
        elif self._task is not None:
            directory = getattr(self._task, "directory", "") or ""
        return InstallSnapshot(
            phase=self.phase,
            downloaded=self.downloaded,
            total=self.total,
            error=self.error,
            reason=self.reason,
            version=self.version,
            remaining=self.countdown_remaining(),
            directory=directory)

    def countdown_remaining(self):
        if self.phase == PHASE_COUNTDOWN and self._countdown is not None:
            return self._countdown.remaining()
        return 0.0

    def countdown_expired(self):
        return (self.phase == PHASE_COUNTDOWN
                and self._countdown is not None
                and self._countdown.expired())

    def _fail(self, reason, message):
        self.phase = PHASE_FAILED
        self.reason = reason
        self.error = message

    # ---------- 下载 ----------

    def start(self):
        reason, message = install_block_reason(
            self.result, frozen=self._frozen, current_exe=self.current_exe)
        if reason:
            self._fail(reason, message)
            return False, message
        factory = self._download_factory
        if factory is None:
            factory = lambda value: update_download.DownloadTask(
                value, directory=self.download_directory)
        try:
            task = factory(self.result)
        except Exception as exc:
            message = "无法创建下载任务：" + str(exc)
            self._fail(REASON_INTERNAL, message)
            return False, message
        self._task = task
        self.phase = PHASE_DOWNLOADING
        try:
            task.start()
        except Exception as exc:
            message = "无法开始下载更新：" + str(exc)
            self._fail(REASON_INTERNAL, message)
            return False, message
        return True, "正在后台下载更新 " + self.version + "，应用可继续使用。"

    def poll(self):
        """同步一次下载/倒计时状态；界面按固定间隔调用。"""
        if self.phase == PHASE_DOWNLOADING and self._task is not None:
            state = self._task.snapshot()
            self.downloaded = state.downloaded
            self.total = state.total
            if state.phase == update_download.PHASE_READY:
                self._downloaded = self._task.downloaded
                if self._downloaded is None:
                    self._fail(REASON_INTERNAL,
                               "下载完成但没有可安装的文件。")
                else:
                    self.phase = PHASE_COUNTDOWN
                    self.downloaded = self.total
                    self._countdown = InstallCountdown(
                        self._countdown_seconds, clock=self._clock)
            elif state.phase == update_download.PHASE_FAILED:
                self._fail(state.reason or update_download.REASON_NETWORK,
                           state.error or "下载更新失败。")
            elif state.phase == update_download.PHASE_CANCELLED:
                self.phase = PHASE_CANCELLED
                self.reason = update_download.REASON_CANCELLED
                self.error = "已取消更新，当前版本保持不变。"
        return self.snapshot()

    def cancel(self):
        """取消下载或倒计时；不替换、不重启。"""
        if self.phase == PHASE_DOWNLOADING and self._task is not None:
            self._task.cancel()
            self.phase = PHASE_CANCELLED
            self.reason = update_download.REASON_CANCELLED
            self.error = "已取消更新，当前版本保持不变。"
            return True
        if self.phase == PHASE_COUNTDOWN:
            if self._countdown is not None:
                self._countdown.cancel()
            self._cleanup_download()
            self.phase = PHASE_CANCELLED
            self.reason = update_download.REASON_CANCELLED
            self.error = "已取消更新，当前版本保持不变。"
            return True
        return False

    # ---------- 替换 ----------

    def _cleanup_download(self):
        directory = ""
        if self._downloaded is not None:
            directory = getattr(self._downloaded, "directory", "") or ""
        if directory:
            shutil.rmtree(directory, ignore_errors=True)

    def launch_replacement(self):
        """倒计时到期后启动隐藏助手；应用随后应正常退出。"""
        if self.phase != PHASE_COUNTDOWN:
            return False, "当前没有等待安装的更新。"
        if not self.countdown_expired():
            return False, "更新倒计时尚未结束。"
        if self._downloaded is None:
            message = "没有已校验的更新文件。"
            self._fail(REASON_INTERNAL, message)
            return False, message
        try:
            script = write_assistant_script(self._assistant_directory)
            arguments = build_assistant_arguments(
                self._process_id,
                self.current_exe,
                self._downloaded.exe_path,
                backup_path_for(self.current_exe),
                self.error_file,
                cleanup_dir=self._downloaded.directory,
                timeout_seconds=ASSISTANT_TIMEOUT_SECONDS,
                parent_process_id=self._parent_process_id)
            command = build_assistant_command(script, arguments)
            self._launcher(command)
        except Exception as exc:
            message = "启动更新助手失败：" + str(exc)
            self._fail(REASON_LAUNCH, message)
            self._cleanup_download()
            return False, message
        self.phase = PHASE_RESTARTING
        return True, "更新助手已启动，应用即将退出并完成替换。"