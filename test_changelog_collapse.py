import unittest

from main import (
    CHANGELOG,
    SettingsDialog,
    changelog_default_open,
    changelog_heading,
    changelog_toggle,
)


class ChangelogDefaultOpenTests(unittest.TestCase):
    def test_only_first_entry_is_open_by_default(self):
        self.assertEqual({0}, changelog_default_open(CHANGELOG))

    def test_empty_changelog_has_nothing_open(self):
        self.assertEqual(set(), changelog_default_open([]))

    def test_default_open_is_the_newest_entry(self):
        self.assertEqual("v2.2.0", CHANGELOG[0][0])


class ChangelogToggleTests(unittest.TestCase):
    def test_toggle_adds_a_collapsed_entry(self):
        self.assertEqual({0, 2}, changelog_toggle({0}, 2))

    def test_toggle_removes_an_expanded_entry(self):
        self.assertEqual(set(), changelog_toggle({0}, 0))

    def test_toggling_twice_returns_to_previous_state(self):
        once = changelog_toggle({0}, 3)
        self.assertEqual({0}, changelog_toggle(once, 3))

    def test_entries_toggle_independently(self):
        open_indices = changelog_default_open(CHANGELOG)
        open_indices = changelog_toggle(open_indices, 1)
        open_indices = changelog_toggle(open_indices, 2)
        self.assertEqual({0, 1, 2}, open_indices)
        open_indices = changelog_toggle(open_indices, 1)
        self.assertEqual({0, 2}, open_indices)


class ChangelogHeadingTests(unittest.TestCase):
    def test_expanded_heading_uses_down_arrow(self):
        items = ["a", "b", "c", "d", "e", "f"]
        text = changelog_heading("v2.2.0", "TrayNotify_v2.2.0.exe", items, True)
        self.assertEqual("▼ v2.2.0  TrayNotify_v2.2.0.exe  ·  6 条", text)

    def test_collapsed_heading_uses_right_arrow(self):
        text = changelog_heading("v1.0", "NacosTray_v1.0.exe", ["x"], False)
        self.assertEqual("▶ v1.0  NacosTray_v1.0.exe  ·  1 条", text)


class ChangelogDialogStateTests(unittest.TestCase):
    def dialog(self, open_indices=None):
        dialog = object.__new__(SettingsDialog)
        dialog._changelog_open = (
            changelog_default_open(CHANGELOG) if open_indices is None
            else set(open_indices))
        dialog._changelog_entries = []
        return dialog

    def test_reset_keeps_only_first_entry_open(self):
        dialog = self.dialog({1, 3})

        SettingsDialog._reset_changelog_state(dialog)

        self.assertEqual({0}, dialog._changelog_open)

    def test_dialog_toggle_updates_state(self):
        dialog = self.dialog()

        SettingsDialog._toggle_changelog(dialog, 1)

        self.assertEqual({0, 1}, dialog._changelog_open)

    def test_dialog_toggle_is_independent(self):
        dialog = self.dialog()

        SettingsDialog._toggle_changelog(dialog, 1)
        SettingsDialog._toggle_changelog(dialog, 2)
        SettingsDialog._toggle_changelog(dialog, 1)

        self.assertEqual({0, 2}, dialog._changelog_open)


if __name__ == "__main__":
    unittest.main()
