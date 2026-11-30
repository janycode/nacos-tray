import unittest
from unittest.mock import patch

import daozai_sink
import notifier


class FakeTray:
    def __init__(self):
        self.callbacks = {}
        self.balloons = []

    def show_balloon(self, title, message, icon_type):
        self.balloons.append((title, message, icon_type))


class NotifierSourceFilterTests(unittest.TestCase):
    def make_center(self, events, enabled):
        return notifier.NotifierCenter(
            None,
            tray_getter=lambda: None,
            palette_getter=lambda: {},
            style_getter=lambda: notifier.STYLE_DEFAULT,
            on_click=lambda event: None,
            remote_emit=events.append,
            enabled_sources=lambda: enabled,
        )

    def test_update_event_survives_disabled_notification_sources(self):
        events = []
        center = self.make_center(events, {"nacos": False, "jenkins": False})

        center.notify_batch([{
            "title": "发现新版本 v2.3.0",
            "body": "当前版本：v2.2.0",
            "source": "update",
            "clickable": True,
        }])

        self.assertEqual(1, len(events))
        self.assertEqual("update", events[0]["source"])

    def test_disabled_known_source_is_still_filtered(self):
        events = []
        center = self.make_center(events, {"nacos": False, "jenkins": True})

        center.notify_batch([{"title": "Nacos 事件", "source": "nacos"}])
        center.notify_batch([{"title": "Jenkins 事件", "source": "jenkins"}])

        self.assertEqual(1, len(events))
        self.assertEqual("jenkins", events[0]["source"])

    def test_update_event_survives_an_empty_source_map(self):
        events = []
        center = self.make_center(events, {})

        center.notify_batch([{"title": "发现新版本", "source": "update"}])

        self.assertEqual(1, len(events))

    def test_source_less_event_is_not_filtered(self):
        events = []
        center = self.make_center(events, {"nacos": False, "jenkins": False})

        center.notify_batch([{"title": "通用提示", "source": ""}])

        self.assertEqual(1, len(events))

    def test_unknown_source_is_filtered_instead_of_allowed(self):
        events = []
        center = self.make_center(events, {"nacos": True, "jenkins": True})

        center.notify_batch([{"title": "未知来源", "source": "mystery"}])

        self.assertEqual([], events)


class NativeBalloonCallbackTests(unittest.TestCase):
    def make_center(self, tray, clicked):
        return notifier.NotifierCenter(
            None,
            tray_getter=lambda: tray,
            palette_getter=lambda: {},
            style_getter=lambda: notifier.STYLE_DEFAULT,
            on_click=clicked.append,
            enabled_sources=lambda: {"nacos": True, "jenkins": True},
        )

    def event(self, **changes):
        value = {
            "title": "发现新版本 v2.3.0",
            "body": "当前版本：v2.2.0",
            "level": "info",
            "source": "update",
            "clickable": True,
        }
        value.update(changes)
        return value

    def test_timeout_dismisses_and_click_stays_available(self):
        tray = FakeTray()
        clicked = []
        dismissed = []
        center = self.make_center(tray, clicked)
        event = self.event(on_dismiss=dismissed.append)

        center.notify_batch([event])

        self.assertEqual(1, len(tray.balloons))
        self.assertIn("balloon_click", tray.callbacks)
        self.assertIn("balloon_timeout", tray.callbacks)

        tray.callbacks["balloon_timeout"]()
        self.assertEqual([event], dismissed)

        tray.callbacks["balloon_click"]()
        self.assertEqual([event], clicked)

    def test_later_balloon_without_dismiss_clears_stale_timeout(self):
        tray = FakeTray()
        center = self.make_center(tray, [])

        center.notify_batch([self.event(on_dismiss=lambda event: None)])
        center.notify_batch([self.event(title="普通通知", clickable=False)])

        self.assertNotIn("balloon_timeout", tray.callbacks)
        self.assertNotIn("balloon_click", tray.callbacks)


class DaozaiSourcePrefixTests(unittest.TestCase):
    def test_update_source_gets_a_prefix(self):
        self.assertEqual("[Update] ", daozai_sink.SOURCE_PREFIX.get("update"))

    def test_send_once_prefixes_update_titles(self):
        captured = {}

        def fake_request(creds, method, **fields):
            captured.update(fields)
            return {"ok": True}

        with patch.object(daozai_sink, "_load_credentials",
                          return_value={}), \
                patch.object(daozai_sink, "_request", fake_request):
            ok, error = daozai_sink.send_once(
                "creds.json",
                {"source": "update", "title": "发现新版本", "body": "更新说明"})

        self.assertTrue(ok, error)
        self.assertEqual("[Update] 发现新版本", captured["title"])


if __name__ == "__main__":
    unittest.main()