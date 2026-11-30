"""主窗口打开时的更新提示：路由、抑制与弹窗动作测试。

不创建真实 Tk 窗口，只验证「什么时候用弹窗、什么时候用气泡、
没有缓存时是否补查一次」，以及弹窗三个动作的转发对象。
"""
import unittest
from unittest.mock import patch

import main
import update_check
import update_prompt
from main import TrayNotifyApp, UpdateDialog

CURRENT = "v2.2.1"


def available_result(tag="v2.2.2", current=CURRENT):
    return update_check.UpdateCheckResult(
        status=update_check.STATUS_AVAILABLE,
        current_version=current,
        latest_version=tag,
        checked_at="2026-11-30 10:00:00",
        message="发现新版本 " + tag,
        summary="修复若干问题",
        asset_name="TrayNotify_" + tag + ".exe",
        checksums_name="SHA256SUMS.txt",
        asset_url="https://example.invalid/TrayNotify_" + tag + ".exe",
        checksums_url="https://example.invalid/SHA256SUMS.txt",
    )


class FakeRoot:
    def __init__(self, state="normal", alive=True):
        self._state = state
        self._alive = alive

    def state(self):
        return self._state

    def winfo_exists(self):
        return 1 if self._alive else 0


class FakeController:
    def __init__(self, checking=False):
        self.checking = checking


class PopupRoutingTests(unittest.TestCase):
    def make_app(self, state="normal", checking=False):
        app = object.__new__(TrayNotifyApp)
        app.root = FakeRoot(state)
        app._last_update_prompt_version = ""
        app._last_update_prompt_at = 0.0
        app._update_dialog = None
        app.update_check_result = None
        app._update_controller = FakeController(checking)
        app.prompts = []
        app.checks = []
        app._open_update_dialog = lambda result: app.prompts.append(
            ("dialog", result))
        app._show_update_prompt = lambda result: app.prompts.append(
            ("bubble", result))
        app.start_update_check = (
            lambda manual=False: app.checks.append(manual) or True)
        return app

    def test_main_window_visible_follows_root_state(self):
        self.assertTrue(self.make_app("normal")._main_window_visible())
        self.assertTrue(self.make_app("zoomed")._main_window_visible())
        self.assertFalse(self.make_app("withdrawn")._main_window_visible())
        self.assertFalse(self.make_app("iconic")._main_window_visible())

    def test_visible_window_opens_dialog(self):
        app = self.make_app("normal")
        result = available_result()

        self.assertTrue(TrayNotifyApp._prompt_update(app, result))
        self.assertEqual([("dialog", result)], app.prompts)

    def test_hidden_window_uses_bubble(self):
        app = self.make_app("withdrawn")
        result = available_result()

        self.assertTrue(TrayNotifyApp._prompt_update(app, result))
        self.assertEqual([("bubble", result)], app.prompts)

    def test_result_without_latest_version_is_not_prompted(self):
        app = self.make_app("normal")
        result = update_check.error_result(CURRENT, "网络连接失败")

        self.assertFalse(TrayNotifyApp._prompt_update(app, result))
        self.assertEqual([], app.prompts)

    def test_on_show_prompts_cached_available_result_without_check(self):
        app = self.make_app("normal")
        result = available_result()
        app.update_check_result = result
        prompted = []
        app._prompt_update = lambda value: prompted.append(value) or True

        TrayNotifyApp._prompt_update_on_show(app)

        self.assertEqual([result], prompted)
        self.assertEqual([], app.checks)

    def test_on_show_keeps_a_cached_up_to_date_result_without_check(self):
        app = self.make_app("normal")
        app.update_check_result = update_check.UpdateCheckResult(
            status=update_check.STATUS_UP_TO_DATE,
            current_version=CURRENT,
            latest_version=CURRENT,
            checked_at="2026-11-30 10:00:00")

        TrayNotifyApp._prompt_update_on_show(app)

        self.assertEqual([], app.checks)
        self.assertEqual([], app.prompts)

    def test_on_show_checks_once_when_no_result_cached(self):
        app = self.make_app("normal")

        TrayNotifyApp._prompt_update_on_show(app)

        self.assertEqual([False], app.checks)

    def test_on_show_waits_for_an_in_flight_check(self):
        app = self.make_app("normal", checking=True)

        TrayNotifyApp._prompt_update_on_show(app)

        self.assertEqual([], app.checks)

    def test_open_update_dialog_reuses_a_live_instance(self):
        app = self.make_app("normal")
        instances = []

        class FakeDialog:
            def __init__(self, parent, owner):
                self.window = FakeRoot("normal")
                self.shown = []
                instances.append(self)

            def show(self, result):
                self.shown.append(result)

        result = available_result()
        with patch.object(main, "UpdateDialog", FakeDialog):
            TrayNotifyApp._open_update_dialog(app, result)
            TrayNotifyApp._open_update_dialog(app, result)

        self.assertEqual(1, len(instances))
        self.assertEqual([result, result], instances[0].shown)

    def test_open_update_dialog_rebuilds_a_destroyed_instance(self):
        app = self.make_app("normal")
        instances = []

        class FakeDialog:
            def __init__(self, parent, owner):
                self.window = FakeRoot("normal", alive=False)
                instances.append(self)

            def show(self, result):
                pass

        with patch.object(main, "UpdateDialog", FakeDialog):
            TrayNotifyApp._open_update_dialog(app, available_result())
            TrayNotifyApp._open_update_dialog(app, available_result())

        self.assertEqual(2, len(instances))


class FakeVar:
    def __init__(self):
        self.value = ""

    def set(self, value):
        self.value = value


class FakeWindow:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class FakeDialogApp:
    def __init__(self, install_status=update_prompt.INSTALL_STARTED):
        self.deferred = []
        self.skipped = []
        self.installed = []
        self.unregistered = False
        self.about_opened = False
        self._install_status = install_status

    def defer_update(self, result):
        self.deferred.append(result)

    def skip_update_version(self, version):
        self.skipped.append(version)

    def start_update_install(self, result):
        self.installed.append(result)
        return self._install_status, "已开始准备更新。"

    def _unregister_dialog(self, key, window):
        self.unregistered = True

    def _open_update_about(self):
        self.about_opened = True


class UpdateDialogActionTests(unittest.TestCase):
    def make_dialog(self, app, result=None):
        dialog = object.__new__(UpdateDialog)
        dialog.app = app
        dialog.parent = None
        dialog.result = result
        dialog.window = FakeWindow()
        dialog._status_var = FakeVar()
        return dialog

    def test_install_starts_and_opens_about(self):
        app = FakeDialogApp()
        result = available_result()
        dialog = self.make_dialog(app, result)

        UpdateDialog._install(dialog)

        self.assertEqual([result], app.installed)
        self.assertTrue(app.about_opened)
        self.assertTrue(dialog.window.destroyed)

    def test_install_failure_only_reports_status(self):
        app = FakeDialogApp(install_status=update_prompt.INSTALL_NOT_WIRED)
        dialog = self.make_dialog(app, available_result())

        UpdateDialog._install(dialog)

        self.assertFalse(dialog.window.destroyed)
        self.assertTrue(dialog._status_var.value)

    def test_defer_snoozes_and_closes(self):
        app = FakeDialogApp()
        result = available_result()
        dialog = self.make_dialog(app, result)

        UpdateDialog._defer(dialog)

        self.assertEqual([result], app.deferred)
        self.assertTrue(dialog.window.destroyed)
        self.assertTrue(app.unregistered)

    def test_skip_records_the_version_and_closes(self):
        app = FakeDialogApp()
        result = available_result(tag="v2.2.2")
        dialog = self.make_dialog(app, result)

        UpdateDialog._skip(dialog)

        self.assertEqual(["v2.2.2"], app.skipped)
        self.assertTrue(dialog.window.destroyed)


if __name__ == "__main__":
    unittest.main()
