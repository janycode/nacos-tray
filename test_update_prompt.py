import json
import tempfile
import unittest
from pathlib import Path

import update_check
import update_prompt

CURRENT = "v2.2.0"
DAY = 24 * 60 * 60
T0 = 1_700_000_000.0


def asset(name):
    return {"name": name,
            "browser_download_url": "https://example.invalid/" + name,
            "size": 1024}


def release(tag="v2.3.0", body=None):
    if body is None:
        body = "# " + tag + "\n\n- 新增自动更新提示\n- 修复托盘图标闪烁\n"
    return {
        "tag_name": tag,
        "name": "Tray Notify Tool " + tag,
        "draft": False,
        "prerelease": False,
        "body": body,
        "html_url": "https://github.com/janycode/nacos-tray/releases/tag/" + tag,
        "assets": [asset("TrayNotify_" + tag + ".exe"), asset("SHA256SUMS.txt")],
    }


def available_result(tag="v2.3.0"):
    return update_check.evaluate_releases([release(tag)], CURRENT,
                                          checked_at="2023-11-14 22:13:20")


def up_to_date_result():
    return update_check.evaluate_releases([release("v2.2.0")], CURRENT,
                                          checked_at="2023-11-14 22:13:20")


def error_result():
    return update_check.error_result(CURRENT, "网络连接失败，请检查网络或代理设置")


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class PromptTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / ".tray-notify" / "update_state.json"
        self.clock = Clock()

    def store(self):
        return update_prompt.UpdateStateStore(self.path)

    def controller(self, check=None, installer=None):
        return update_prompt.UpdateController(
            store=self.store(),
            current_version=CURRENT,
            check=check,
            clock=self.clock,
            installer=installer)


class AutoCheckRhythmTests(PromptTestCase):
    def test_first_start_is_due(self):
        controller = self.controller()

        self.assertTrue(controller.auto_check_due())
        self.assertEqual(0.0, controller.seconds_until_auto_check())

    def test_successful_check_is_not_repeated_within_24_hours(self):
        controller = self.controller(check=lambda version: available_result())
        controller.check_now()

        self.clock.now = T0 + DAY - 1
        self.assertFalse(controller.auto_check_due())
        self.assertEqual(1.0, controller.seconds_until_auto_check())

    def test_exactly_24_hours_after_success_is_due_again(self):
        controller = self.controller(check=lambda version: available_result())
        controller.check_now()

        self.clock.now = T0 + DAY
        self.assertTrue(controller.auto_check_due())

    def test_after_24_hours_is_due_again(self):
        controller = self.controller(check=lambda version: up_to_date_result())
        controller.check_now()

        self.clock.now = T0 + DAY + 60
        self.assertTrue(controller.auto_check_due())

    def test_failed_check_does_not_move_last_success(self):
        controller = self.controller(check=lambda version: error_result())
        outcome = controller.check_now()

        self.assertEqual(update_check.STATUS_ERROR, outcome.result.status)
        self.clock.now = T0 + 1
        self.assertTrue(controller.auto_check_due())
        self.assertEqual(0.0, controller.seconds_until_auto_check())

    def test_manual_check_is_not_limited_by_rhythm(self):
        calls = []

        def check(version):
            calls.append(version)
            return available_result()

        controller = self.controller(check=check)
        controller.check_now()
        self.clock.now = T0 + 60

        self.assertIsNone(controller.auto_check_now())
        self.assertEqual(1, len(calls))

        outcome = controller.check_now()
        self.assertIsNotNone(outcome)
        self.assertEqual(2, len(calls))

    def test_only_one_check_runs_at_a_time(self):
        controller = self.controller(check=lambda version: available_result())

        self.assertTrue(controller.begin_check())
        self.assertFalse(controller.begin_check())
        self.assertTrue(controller.checking)

        controller.finish_check(available_result())
        self.assertFalse(controller.checking)
        self.assertTrue(controller.begin_check())


class StatePersistenceTests(PromptTestCase):
    def test_last_success_survives_restart(self):
        first = self.controller(check=lambda version: available_result())
        first.check_now()

        self.clock.now = T0 + 60
        restarted = self.controller()

        self.assertFalse(restarted.auto_check_due())
        self.clock.now = T0 + DAY
        self.assertTrue(restarted.auto_check_due())

    def test_snooze_deadline_survives_restart(self):
        first = self.controller()
        first.snooze()

        restarted = self.controller()
        self.assertEqual(
            update_prompt.PROMPT_SNOOZED,
            restarted.prompt_decision(available_result()))

        self.clock.now = T0 + DAY
        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            restarted.prompt_decision(available_result()))

    def test_skipped_version_survives_restart(self):
        first = self.controller()
        first.skip("v2.3.0")

        restarted = self.controller()
        self.assertEqual(
            update_prompt.PROMPT_SKIPPED,
            restarted.prompt_decision(available_result("v2.3.0")))
        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            restarted.prompt_decision(available_result("v2.3.1")))

    def test_corrupt_state_file_falls_back_to_defaults(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")

        state = self.store().load()

        self.assertEqual(0.0, state.last_success_at)
        self.assertEqual(0.0, state.snooze_until)
        self.assertEqual("", state.skipped_version)

    def test_state_is_written_below_tray_notify_directory(self):
        controller = self.controller(check=lambda version: available_result())
        controller.check_now()

        self.assertTrue(self.path.exists())
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(T0, stored["last_success_at"])


class PromptDecisionTests(PromptTestCase):
    def test_available_update_prompts_on_fresh_state(self):
        controller = self.controller()

        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            controller.prompt_decision(available_result()))

    def test_snooze_suppresses_for_24_hours(self):
        controller = self.controller()
        controller.snooze()

        self.clock.now = T0 + DAY - 1
        self.assertEqual(
            update_prompt.PROMPT_SNOOZED,
            controller.prompt_decision(available_result()))

        self.clock.now = T0 + DAY
        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            controller.prompt_decision(available_result()))

    def test_closing_the_prompt_is_treated_as_snooze(self):
        controller = self.controller()
        controller.dismiss_prompt()

        self.assertEqual(T0 + DAY, controller.state.snooze_until)
        self.assertEqual(
            update_prompt.PROMPT_SNOOZED,
            controller.prompt_decision(available_result()))

    def test_skip_stays_until_a_higher_stable_version(self):
        controller = self.controller()
        controller.skip("v2.3.0")

        self.assertEqual(
            update_prompt.PROMPT_SKIPPED,
            controller.prompt_decision(available_result("v2.3.0")))
        self.assertEqual(
            update_prompt.PROMPT_SKIPPED,
            controller.prompt_decision(available_result("v2.2.9")))
        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            controller.prompt_decision(available_result("v2.3.1")))
        self.assertEqual(
            update_prompt.PROMPT_ALLOWED,
            controller.prompt_decision(available_result("v2.10.0")))

    def test_up_to_date_result_never_prompts(self):
        controller = self.controller()

        self.assertEqual(
            update_prompt.PROMPT_NONE,
            controller.prompt_decision(up_to_date_result()))

    def test_error_result_never_prompts(self):
        controller = self.controller()

        self.assertEqual(
            update_prompt.PROMPT_NONE,
            controller.prompt_decision(error_result()))

    def test_successful_check_returns_prompt_decision(self):
        controller = self.controller(check=lambda version: available_result())

        outcome = controller.check_now()

        self.assertTrue(outcome.should_prompt)
        self.assertEqual(update_prompt.PROMPT_ALLOWED, outcome.prompt)
        self.assertEqual("v2.3.0", outcome.result.latest_version)


class InstallEntryTests(PromptTestCase):
    def test_install_without_executor_reports_not_wired(self):
        controller = self.controller()

        status, message = controller.request_install(available_result())

        self.assertEqual(update_prompt.INSTALL_NOT_WIRED, status)
        self.assertIn("不会下载", message)

    def test_install_invokes_injected_executor(self):
        received = []
        controller = self.controller(installer=received.append)

        status, message = controller.request_install(available_result())

        self.assertEqual(update_prompt.INSTALL_STARTED, status)
        self.assertEqual(1, len(received))
        self.assertEqual("v2.3.0", received[0].latest_version)
        self.assertTrue(message)

    def test_install_executor_failure_is_reported(self):
        def broken_installer(result):
            raise RuntimeError("磁盘空间不足")

        controller = self.controller(installer=broken_installer)

        status, message = controller.request_install(available_result())

        self.assertEqual(update_prompt.INSTALL_FAILED, status)
        self.assertIn("磁盘空间不足", message)

    def test_install_requires_an_available_result(self):
        controller = self.controller(installer=lambda result: None)

        self.assertEqual(
            update_prompt.INSTALL_UNAVAILABLE,
            controller.request_install(up_to_date_result())[0])
        self.assertEqual(
            update_prompt.INSTALL_UNAVAILABLE,
            controller.request_install(None)[0])


if __name__ == "__main__":
    unittest.main()