import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import update_check
import update_prompt
from main import TrayNotifyApp

CURRENT = "v2.2.0"
DAY = 24 * 60 * 60
T0 = 1_700_000_000.0


def asset(name):
    return {"name": name,
            "browser_download_url": "https://example.invalid/" + name,
            "size": 1024}


def available_result(tag="v2.3.0"):
    release = {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "body": "- 新增自动更新提示\n",
        "html_url": "https://github.com/janycode/nacos-tray/releases/tag/" + tag,
        "assets": [asset("TrayNotify_" + tag + ".exe"),
                   asset("SHA256SUMS.txt")],
    }
    return update_check.evaluate_releases(
        [release], CURRENT, checked_at="2023-11-14 22:13:20")


class FakeClock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class FakeRoot:
    """记录 after 排程；error 用于模拟主窗口已销毁。"""

    def __init__(self, error=None, state="withdrawn"):
        self.error = error
        self.state_value = state
        self.jobs = []
        self.cancelled = []

    def state(self):
        return self.state_value

    def after(self, delay, callback):
        if self.error is not None:
            raise self.error
        self.jobs.append((int(delay), callback))
        return len(self.jobs)

    def after_cancel(self, job):
        self.cancelled.append(job)


class RuntimeHelpers(object):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = (Path(self._tmp.name)
                     / ".tray-notify" / "update_state.json")
        self.clock = FakeClock()

    def controller(self):
        return update_prompt.UpdateController(
            store=update_prompt.UpdateStateStore(self.path),
            current_version=CURRENT,
            clock=self.clock)

    def app(self, controller, root, result=None):
        app = object.__new__(TrayNotifyApp)
        app._update_controller = controller
        app._update_check_job = None
        app._update_remind_job = None
        app.root = root
        app.running = True
        app.update_check_result = result
        app._last_update_prompt_version = ""
        app._last_update_prompt_at = 0.0
        app._update_dialog = None
        app._refresh_update_dialogs = lambda busy=False: None
        prompts = []
        checks = []
        app._show_update_prompt = prompts.append
        app.start_update_check = (
            lambda manual=False: checks.append(manual) or True)
        return app, prompts, checks

    def run_delay_zero_jobs(self, root):
        jobs = [job for job in root.jobs if job[0] == 0]
        for _, callback in jobs:
            callback()


class RuntimeTestCase(RuntimeHelpers, unittest.TestCase):
    def test_startup_restores_a_future_snooze_reminder(self):
        first = self.controller()
        first.snooze()
        self.clock.now = T0 + 3600
        restarted = self.controller()
        app, _, _ = self.app(restarted, FakeRoot())

        app._start_update_timers()

        delays = [job[0] for job in app.root.jobs]
        self.assertIn(3000, delays)
        self.assertIn((DAY - 3600) * 1000, delays)

    def test_expired_snooze_after_restart_triggers_one_forced_check(self):
        controller = self.controller()
        controller.state.last_success_at = T0 - 3600
        controller.state.snooze_until = T0 - 60
        controller._save()
        restarted = self.controller()
        app, prompts, checks = self.app(restarted, FakeRoot())

        app._start_update_timers()
        self.run_delay_zero_jobs(app.root)

        self.assertEqual([False], checks)
        self.assertEqual([], prompts)

    def test_expired_snooze_with_cached_result_prompts_without_a_check(self):
        controller = self.controller()
        controller.state.last_success_at = T0 - 3600
        controller.state.snooze_until = T0 - 60
        controller._save()
        result = available_result()
        app, prompts, checks = self.app(
            self.controller(), FakeRoot(), result=result)

        app._start_update_timers()
        self.run_delay_zero_jobs(app.root)

        self.assertEqual([], checks)
        self.assertEqual([result], prompts)

    def test_expired_snooze_with_only_a_failed_result_checks_again(self):
        controller = self.controller()
        controller.state.last_success_at = T0 - 3600
        controller.state.snooze_until = T0 - 60
        controller._save()
        failed = update_check.error_result(CURRENT, "网络连接失败")
        app, prompts, checks = self.app(
            self.controller(), FakeRoot(), result=failed)

        app._start_update_timers()
        self.run_delay_zero_jobs(app.root)

        self.assertEqual([False], checks)
        self.assertEqual([], prompts)

    def test_reminder_does_not_duplicate_an_in_flight_check(self):
        controller = self.controller()
        controller.state.last_success_at = T0 - 3600
        controller.state.snooze_until = T0 - 60
        self.assertTrue(controller.begin_check())
        self.addCleanup(controller.abort_check)
        app, prompts, checks = self.app(
            controller, FakeRoot(), result=available_result())

        app._start_update_timers()
        self.run_delay_zero_jobs(app.root)

        self.assertEqual([], checks)
        self.assertEqual([], prompts)

    def test_same_version_is_prompted_only_once_within_seconds(self):
        app, prompts, _ = self.app(
            self.controller(), FakeRoot(), result=available_result())
        app._last_update_prompt_version = ""
        app._last_update_prompt_at = 0.0
        result = available_result()

        TrayNotifyApp._prompt_update(app, result)
        TrayNotifyApp._prompt_update(app, result)

        self.assertEqual([result], prompts)

    def test_reminder_defers_to_an_auto_check_that_is_already_due(self):
        controller = self.controller()
        controller.state.last_success_at = 0.0
        controller.state.snooze_until = T0 - 60
        app, prompts, checks = self.app(
            controller, FakeRoot(), result=available_result())

        app._start_update_timers()
        self.run_delay_zero_jobs(app.root)

        self.assertEqual([], checks)
        self.assertEqual([], prompts)


class BackgroundCheckFailureTests(RuntimeHelpers, unittest.TestCase):
    def test_lost_main_thread_cleanup_aborts_the_check(self):
        controller = self.controller()
        app, _, _ = self.app(controller, FakeRoot(
            error=RuntimeError("main window destroyed")))

        with patch.object(
                update_check, "check_for_update",
                return_value=available_result()):
            started = app.start_update_check(manual=False)
        self.assertTrue(started)

        deadline = time.time() + 3
        while controller.checking and time.time() < deadline:
            time.sleep(0.01)

        self.assertFalse(controller.checking)
        self.assertIsNone(controller.last_result)
        self.assertEqual(0.0, controller.state.last_success_at)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()