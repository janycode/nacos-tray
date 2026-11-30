import json
import os
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import update_check
import update_download
import update_install

CURRENT = "v2.2.0"
VERSION = "v2.3.0"
EXE_NAME = "TrayNotify_v2.3.0.exe"
SUMS_NAME = "SHA256SUMS.txt"
EXE_URL = "https://example.invalid/" + EXE_NAME
SUMS_URL = "https://example.invalid/" + SUMS_NAME


def asset(name, url):
    return {"name": name, "browser_download_url": url, "size": 1024}


def available_result():
    release = {
        "tag_name": VERSION,
        "draft": False,
        "prerelease": False,
        "body": "- 测试更新",
        "html_url": "https://github.com/janycode/nacos-tray/releases/tag/" + VERSION,
        "assets": [asset(EXE_NAME, EXE_URL), asset(SUMS_NAME, SUMS_URL)],
    }
    return update_check.evaluate_releases([release], CURRENT)


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeTask:
    def __init__(self, state, downloaded=None):
        self.state = state
        self.downloaded = downloaded
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def snapshot(self):
        return self.state


class FakeLauncher:
    def __init__(self, error=None):
        self.commands = []
        self.error = error

    def __call__(self, command):
        self.commands.append(list(command))
        if self.error is not None:
            raise self.error
        return object()


def downloaded_update(directory, exe_path, version=VERSION):
    return update_download.DownloadedUpdate(
        directory=directory,
        exe_path=exe_path,
        checksums_path=os.path.join(directory, SUMS_NAME),
        asset_name=EXE_NAME,
        version=version,
        sha256="0" * 64)


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.install_dir = self.root / "install"
        self.install_dir.mkdir()
        self.target = self.install_dir / "TrayNotify_v2.2.0.exe"
        self.target.write_bytes(b"old version")
        self.error_file = self.root / ".tray-notify" / "update-error.json"
        self.download_dir = self.root / "download"
        self.download_dir.mkdir()
        self.new_exe = self.download_dir / EXE_NAME
        self.new_exe.write_bytes(b"new version")
        self.clock = FakeClock()

    def manager(self, result=None, task=None, launcher=None, frozen=True,
                download_factory=None):
        task = task or FakeTask(update_download.DownloadState(
            update_download.PHASE_READY),
            downloaded=downloaded_update(
                str(self.download_dir), str(self.new_exe)))
        launcher = launcher or FakeLauncher()
        factory = download_factory or (lambda value: task)
        manager = update_install.UpdateInstallManager(
            result or available_result(),
            current_exe=str(self.target),
            error_file=str(self.error_file),
            download_factory=factory,
            launcher=launcher,
            process_id=4321,
            clock=self.clock,
            frozen=frozen)
        return manager, task, launcher


class InstallGateTests(InstallTestCase):
    def test_source_mode_refuses_even_when_update_is_available(self):
        created = []
        manager, task, _ = self.manager(
            frozen=False, download_factory=lambda value: created.append(value))

        ok, message = manager.start()

        self.assertFalse(ok)
        self.assertIn("源码", message)
        self.assertEqual([], created)
        self.assertEqual(update_install.PHASE_FAILED, manager.snapshot().phase)
        self.assertEqual(update_install.REASON_SOURCE_MODE,
                         manager.snapshot().reason)

    def test_source_mode_gate_does_not_need_an_existing_executable(self):
        reason, message = update_install.install_block_reason(
            available_result(), frozen=False,
            current_exe=str(self.root / "missing.exe"))

        self.assertEqual(update_install.REASON_SOURCE_MODE, reason)
        self.assertIn("源码", message)

    def test_unsafe_download_url_is_refused(self):
        result = replace(available_result(),
                         checksums_url="http://example.invalid/SHA256SUMS.txt")

        reason, message = update_install.install_block_reason(
            result, frozen=True, current_exe=str(self.target))

        self.assertEqual(update_download.REASON_UNSAFE_URL, reason)
        self.assertIn("HTTPS", message)

    def test_missing_executable_is_refused(self):
        reason, _ = update_install.install_block_reason(
            available_result(), frozen=True,
            current_exe=str(self.root / "missing.exe"))

        self.assertEqual(update_install.REASON_MISSING_EXE, reason)

    def test_available_release_in_release_mode_is_allowed(self):
        reason, message = update_install.install_block_reason(
            available_result(), frozen=True, current_exe=str(self.target))

        self.assertEqual("", reason)
        self.assertEqual("", message)


class InstallProgressTests(InstallTestCase):
    def test_download_progress_is_exposed(self):
        task = FakeTask(update_download.DownloadState(
            update_download.PHASE_EXE, downloaded=50, total=100))
        manager, _, _ = self.manager(task=task)

        ok, _ = manager.start()
        snapshot = manager.poll()

        self.assertTrue(ok)
        self.assertTrue(task.started)
        self.assertEqual(update_install.PHASE_DOWNLOADING, snapshot.phase)
        self.assertEqual(50, snapshot.downloaded)
        self.assertEqual(100, snapshot.total)
        self.assertEqual(0.5, snapshot.ratio)

    def test_download_failure_is_reported(self):
        task = FakeTask(update_download.DownloadState(
            update_download.PHASE_FAILED,
            error="SHA256 校验失败：下载的文件与校验值不一致",
            reason=update_download.REASON_HASH_MISMATCH))
        manager, _, _ = self.manager(task=task)

        manager.start()
        snapshot = manager.poll()

        self.assertEqual(update_install.PHASE_FAILED, snapshot.phase)
        self.assertEqual(update_download.REASON_HASH_MISMATCH,
                         snapshot.reason)
        self.assertIn("SHA256", snapshot.error)

    def test_cancelled_download_is_reported(self):
        task = FakeTask(update_download.DownloadState(
            update_download.PHASE_CANCELLED,
            reason=update_download.REASON_CANCELLED, error="已取消"))
        manager, _, _ = self.manager(task=task)

        manager.start()
        snapshot = manager.poll()

        self.assertEqual(update_install.PHASE_CANCELLED, snapshot.phase)


class CountdownTests(InstallTestCase):
    def test_ready_download_starts_five_second_countdown(self):
        manager, _, _ = self.manager()

        manager.start()
        snapshot = manager.poll()

        self.assertEqual(update_install.PHASE_COUNTDOWN, snapshot.phase)
        self.assertEqual(5.0, snapshot.remaining)
        self.assertFalse(manager.countdown_expired())

        self.clock.now += 4.0
        snapshot = manager.poll()
        self.assertEqual(1.0, snapshot.remaining)
        self.assertFalse(manager.countdown_expired())

        self.clock.now += 1.0
        manager.poll()
        self.assertTrue(manager.countdown_expired())

    def test_cancel_during_countdown_never_launches_or_replaces(self):
        launcher = FakeLauncher()
        manager, _, _ = self.manager(launcher=launcher)
        manager.start()
        manager.poll()

        self.assertTrue(manager.cancel())
        self.assertEqual(update_install.PHASE_CANCELLED,
                         manager.snapshot().phase)
        self.clock.now += 30.0
        manager.poll()

        self.assertFalse(manager.countdown_expired())
        self.assertEqual([], launcher.commands)
        self.assertFalse(self.download_dir.exists())

    def test_cancel_before_countdown_cancels_download_task(self):
        task = FakeTask(update_download.DownloadState(
            update_download.PHASE_EXE, downloaded=10, total=100))
        manager, _, _ = self.manager(task=task)
        manager.start()
        manager.poll()

        self.assertTrue(manager.cancel())
        self.assertTrue(task.cancelled)
        self.assertEqual(update_install.PHASE_CANCELLED,
                         manager.snapshot().phase)

    def test_launch_is_refused_before_countdown_expires(self):
        launcher = FakeLauncher()
        manager, _, _ = self.manager(launcher=launcher)
        manager.start()
        manager.poll()

        ok, message = manager.launch_replacement()

        self.assertFalse(ok)
        self.assertIn("倒计时", message)
        self.assertEqual([], launcher.commands)

    def test_expired_countdown_launches_hidden_assistant(self):
        launcher = FakeLauncher()
        manager, _, _ = self.manager(launcher=launcher)
        manager.start()
        manager.poll()
        self.clock.now += 5.0
        manager.poll()

        ok, message = manager.launch_replacement()

        self.assertTrue(ok)
        self.assertEqual(update_install.PHASE_RESTARTING,
                         manager.snapshot().phase)
        self.assertEqual(1, len(launcher.commands))
        command = launcher.commands[0]
        self.assertIn("-File", command)
        self.assertIn("-ProcessId", command)
        self.assertIn("4321", command)
        self.assertIn(str(self.target), command)
        self.assertIn(str(self.new_exe), command)
        self.assertIn(str(self.target) + ".bak", command)
        self.assertNotIn("-SkipLaunch", command)

    def test_launcher_failure_is_reported_and_keeps_current_version(self):
        launcher = FakeLauncher(error=OSError("PowerShell 不可用"))
        manager, _, _ = self.manager(launcher=launcher)
        manager.start()
        manager.poll()
        self.clock.now += 5.0
        manager.poll()

        ok, message = manager.launch_replacement()

        self.assertFalse(ok)
        self.assertIn("PowerShell", message)
        snapshot = manager.snapshot()
        self.assertEqual(update_install.PHASE_FAILED, snapshot.phase)
        self.assertTrue(self.target.exists())


class AssistantScriptTests(unittest.TestCase):
    def test_script_uses_argument_list_and_avoids_readonly_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = update_install.write_assistant_script(tmp)
            text = Path(script).read_text(encoding="utf-8-sig")

            self.assertIn("param(", text)
            self.assertIn("-LiteralPath", text)
            self.assertIn("Move-Item", text)
            self.assertIn("Get-Process", text)
            self.assertIn("Start-Sleep", text)
            self.assertNotIn("$PID", text)
            self.assertIn("$ProcessId", text)
            self.assertIn("SkipLaunch", text)

            args = update_install.build_assistant_arguments(
                process_id=123, target_exe="C:\\a b\\Tray.exe",
                new_exe="C:\\tmp\\new.exe", backup_exe="C:\\a b\\Tray.exe.bak",
                error_file="C:\\cfg\\update-error.json",
                cleanup_dir="C:\\tmp", timeout_seconds=30, skip_launch=True)
            command = update_install.build_assistant_command(script, args)

            self.assertIsInstance(command, list)
            self.assertIn("-File", command)
            self.assertIn(script, command)
            self.assertIn("C:\\a b\\Tray.exe", command)
            self.assertIn("-SkipLaunch", command)
            self.assertNotIn("-File C:\\a b\\Tray.exe", command)

    def test_launch_uses_hidden_window_without_shell(self):
        captured = {}

        def runner(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs
            return object()

        update_install.launch_assistant(["powershell.exe", "-File", "x.ps1"],
                                        runner=runner)

        self.assertEqual(["powershell.exe", "-File", "x.ps1"],
                         captured["command"])
        self.assertFalse(captured["kwargs"].get("shell", False))
        if os.name == "nt":
            self.assertTrue(captured["kwargs"].get("creationflags"))

    def test_error_file_is_consumed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "update-error.json"
            path.write_text(json.dumps({
                "reason": "replace-failed",
                "message": "文件被占用",
                "at": "2026-11-20 10:00:00",
            }), encoding="utf-8")

            first = update_install.consume_install_error(str(path))
            second = update_install.consume_install_error(str(path))

            self.assertEqual("文件被占用", first["message"])
            self.assertEqual("replace-failed", first["reason"])
            self.assertIsNone(second)
            self.assertFalse(path.exists())

    def test_corrupt_error_file_still_reports_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "update-error.json"
            path.write_text("plain failure text", encoding="utf-8")

            error = update_install.consume_install_error(str(path))

            self.assertIn("plain failure text", error["message"])
            self.assertFalse(path.exists())

    def test_missing_error_file_returns_none(self):
        self.assertIsNone(update_install.consume_install_error(
            os.path.join(tempfile.gettempdir(), "no-such-update-error.json")))


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell"),
                     "需要 Windows PowerShell")
class AssistantPowerShellTests(InstallTestCase):
    def run_assistant(self, new_exe, cleanup_dir, timeout=8):
        assistant_dir = self.root / "assistant"
        script = update_install.write_assistant_script(str(assistant_dir))
        args = update_install.build_assistant_arguments(
            process_id=999999,
            target_exe=str(self.target),
            new_exe=str(new_exe),
            backup_exe=str(self.target) + ".bak",
            error_file=str(self.error_file),
            cleanup_dir=str(cleanup_dir),
            timeout_seconds=timeout,
            skip_launch=True)
        return subprocess.run(
            update_install.build_assistant_command(script, args),
            capture_output=True, text=True, timeout=120)

    def test_assistant_replaces_executable_and_removes_backup_once_confirmed(self):
        config_dir = self.install_dir / ".tray-notify"
        config_dir.mkdir()
        preserved = {
            "config.json": b'{"nacos": {"ip": "127.0.0.1"}}',
            "notes.json": b'{"nacos": {"10.0.0.1": "db"}}',
            "dnd.json": b'{"jenkins": {"build": true}}',
            "jenkins_state.json": b'{"jobs": {"job": {"last_build": 12}}}',
        }
        for name, payload in preserved.items():
            (config_dir / name).write_bytes(payload)
        backup = Path(str(self.target) + ".bak")
        backup.write_bytes(b"older backup")

        completed = self.run_assistant(self.new_exe, self.download_dir)

        self.assertEqual(0, completed.returncode,
                         completed.stderr + completed.stdout)
        self.assertEqual(b"new version", self.target.read_bytes())
        # 新版已确认启动，旧包按约定离场
        self.assertFalse(backup.exists())
        self.assertFalse(Path(str(self.target) + ".pending").exists())
        self.assertFalse(self.download_dir.exists())
        self.assertFalse(self.error_file.exists())
        for name, payload in preserved.items():
            self.assertEqual(payload, (config_dir / name).read_bytes())

    def run_assistant_with_launch(self, target, new_exe, window=1, attempts=2):
        assistant_dir = self.root / "assistant"
        script = update_install.write_assistant_script(str(assistant_dir))
        args = update_install.build_assistant_arguments(
            process_id=999999,
            target_exe=str(target),
            new_exe=str(new_exe),
            backup_exe=str(target) + ".bak",
            error_file=str(self.error_file),
            cleanup_dir=str(self.download_dir),
            timeout_seconds=8,
            pre_launch_delay_seconds=0,
            launch_window_seconds=window,
            launch_max_attempts=attempts)
        self.addCleanup(self.kill_process_tree_under, self.root)
        return subprocess.run(
            update_install.build_assistant_command(script, args),
            capture_output=True, text=True, timeout=120)

    def kill_process_tree_under(self, root):
        needle = str(root).replace("'", "''")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | "
             "Where-Object { $_.CommandLine -like '*" + needle + "*' } | "
             "ForEach-Object { taskkill /PID $_.ProcessId /T /F }"],
            capture_output=True)

    def write_vbs(self, path, body):
        path.write_text(body, encoding="ascii")
        return path

    def test_assistant_keeps_new_version_when_its_window_appears(self):
        target = self.write_vbs(
            self.install_dir / "TrayNotify_v2.2.0.vbs",
            'REM old\nMsgBox "old", 0, "Tray Notify Tool v2.2.3"\n')
        new_exe = self.write_vbs(
            self.download_dir / "TrayNotify_v2.3.0.vbs",
            'REM new\nMsgBox "new", 0, "Tray Notify Tool v2.2.3"\n')

        completed = self.run_assistant_with_launch(target, new_exe, window=6)

        self.assertEqual(0, completed.returncode,
                         completed.stderr + completed.stdout)
        self.assertIn("REM new", target.read_text(encoding="ascii"))
        self.assertFalse(self.error_file.exists())

    def test_assistant_rolls_back_when_new_version_never_opens_a_window(self):
        target = self.write_vbs(
            self.install_dir / "TrayNotify_v2.2.0.vbs",
            'REM old\nWScript.Quit\n')
        new_exe = self.write_vbs(
            self.download_dir / "TrayNotify_v2.3.0.vbs",
            'REM new\nWScript.Quit\n')

        completed = self.run_assistant_with_launch(target, new_exe, window=1)

        self.assertNotEqual(0, completed.returncode,
                            completed.stderr + completed.stdout)
        self.assertIn("REM old", target.read_text(encoding="ascii"))
        self.assertTrue(self.error_file.exists())
        payload = json.loads(self.error_file.read_text(encoding="utf-8-sig"))
        self.assertEqual("launch-failed", payload["reason"])
        self.assertIn("已恢复旧版", payload["message"])

    def test_assistant_rolls_back_when_only_an_error_dialog_appears(self):
        # 真实故障形态：PyInstaller 引导失败只弹一个标题为 Error 的模态框，
        # 进程不会退出，应用主窗口始终不出现。
        target = self.write_vbs(
            self.install_dir / "TrayNotify_v2.2.0.vbs",
            'REM old\nWScript.Quit\n')
        new_exe = self.write_vbs(
            self.download_dir / "TrayNotify_v2.3.0.vbs",
            'REM new\nMsgBox "Failed to load Python DLL", 0, "Error"\n')

        completed = self.run_assistant_with_launch(target, new_exe, window=1)

        self.assertNotEqual(0, completed.returncode,
                            completed.stderr + completed.stdout)
        self.assertIn("REM old", target.read_text(encoding="ascii"))
        payload = json.loads(self.error_file.read_text(encoding="utf-8-sig"))
        self.assertEqual("launch-failed", payload["reason"])

    def test_assistant_rolls_back_when_replacement_fails(self):
        completed = self.run_assistant(
            self.download_dir / "missing.exe", self.download_dir)

        self.assertNotEqual(0, completed.returncode)
        self.assertEqual(b"old version", self.target.read_bytes())
        # 回滚路径不动备份，它此时是旧版唯一的副本
        self.assertEqual(b"old version",
                         Path(str(self.target) + ".bak").read_bytes())
        self.assertFalse(Path(str(self.target) + ".pending").exists())
        self.assertTrue(self.error_file.exists())
        payload = json.loads(self.error_file.read_text(encoding="utf-8-sig"))
        self.assertEqual("replace-failed", payload["reason"])
        self.assertTrue(payload["message"])

        consumed = update_install.consume_install_error(str(self.error_file))
        self.assertEqual(payload["message"], consumed["message"])
        self.assertFalse(self.error_file.exists())
        self.assertIsNone(
            update_install.consume_install_error(str(self.error_file)))


if __name__ == "__main__":
    unittest.main()