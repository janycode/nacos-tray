import unittest

import tray
import tray_v2


class FakeRoot:
    def __init__(self):
        self.calls = []

    def after(self, delay, callback):
        self.calls.append((delay, callback))
        callback()


class BalloonEventTests(unittest.TestCase):
    def make_icon(self, module):
        root = FakeRoot()
        icon = module.TrayIcon(tk_root=root)
        seen = []
        icon.callbacks["balloon_timeout"] = lambda: seen.append("timeout")
        icon.callbacks["balloon_click"] = lambda: seen.append("click")
        return icon, seen

    def check_timeout_and_click(self, module):
        icon, seen = self.make_icon(module)

        icon._wnd_proc(0, module.WM_TRAYICON, 0, module.NIN_BALLOONTIMEOUT)
        self.assertEqual(["timeout"], seen)

        icon._wnd_proc(0, module.WM_TRAYICON, 0, module.NIN_BALLOONUSERCLICK)
        self.assertEqual(["timeout", "click"], seen)

    def test_tray_dispatches_balloon_timeout_and_click(self):
        self.check_timeout_and_click(tray)

    def test_tray_v2_dispatches_balloon_timeout_and_click(self):
        self.check_timeout_and_click(tray_v2)

    def check_timeout_survives_menu_rebuild(self, module):
        icon, _ = self.make_icon(module)
        icon.callbacks["double_click"] = lambda: None

        icon._build_menu()

        self.assertIn("balloon_timeout", icon.callbacks)
        self.assertIn("balloon_click", icon.callbacks)
        self.assertIn("double_click", icon.callbacks)

    def test_tray_keeps_timeout_callback_when_menu_is_rebuilt(self):
        self.check_timeout_survives_menu_rebuild(tray)

    def test_tray_v2_keeps_timeout_callback_when_menu_is_rebuilt(self):
        self.check_timeout_survives_menu_rebuild(tray_v2)


if __name__ == "__main__":
    unittest.main()