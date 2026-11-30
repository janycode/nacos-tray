import unittest

import notifier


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


if __name__ == "__main__":
    unittest.main()