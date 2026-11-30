import unittest
import urllib.error
from datetime import datetime

import update_check

CURRENT = "v2.2.0"


def asset(name, url=None):
    if url is None:
        url = "https://example.invalid/" + name
    item = {"name": name, "size": 1024}
    if url is not False:
        item["browser_download_url"] = url
    return item


def release(tag="v2.3.0", draft=False, prerelease=False, assets=None, body=None):
    if assets is None:
        assets = [asset("TrayNotify_" + tag + ".exe"), asset("SHA256SUMS.txt")]
    if body is None:
        body = "# " + tag + "\n\n- 新增手动检查更新\n- 修复托盘图标闪烁\n"
    return {
        "tag_name": tag,
        "name": "Tray Notify Tool " + tag,
        "draft": draft,
        "prerelease": prerelease,
        "body": body,
        "html_url": "https://github.com/janycode/nacos-tray/releases/tag/" + tag,
        "assets": assets,
    }


def fake_fetch(payload, calls=None):
    def fetch(version, timeout=None):
        if calls is not None:
            calls.append({"version": version, "timeout": timeout})
        return payload

    return fetch


class VersionParsingTests(unittest.TestCase):
    def test_tag_and_bare_forms_are_parsed(self):
        self.assertEqual((2, 2, 0), update_check.parse_version("v2.2.0"))
        self.assertEqual((2, 2, 0), update_check.parse_version("2.2.0"))
        self.assertEqual((10, 0, 3), update_check.parse_version("v10.0.3"))

    def test_non_semver_versions_are_rejected(self):
        for value in ("v2.2", "2", "v2.2.0-rc1", "v2.2.0+build5", "latest", "", None):
            with self.subTest(value=value):
                with self.assertRaises(update_check.InvalidVersion):
                    update_check.parse_version(value)

    def test_comparison_orders_numeric_components(self):
        self.assertEqual(0, update_check.compare_versions("v2.2.0", "2.2.0"))
        self.assertLess(0, update_check.compare_versions("v2.10.0", "v2.9.9"))
        self.assertGreater(0, update_check.compare_versions("v2.2.0", "v2.3.0"))


class EvaluateReleasesTests(unittest.TestCase):
    def test_newer_release_with_required_assets_is_available(self):
        result = update_check.evaluate_releases([release()], CURRENT)

        self.assertEqual(update_check.STATUS_AVAILABLE, result.status)
        self.assertTrue(result.available)
        self.assertEqual(CURRENT, result.current_version)
        self.assertEqual("v2.3.0", result.latest_version)
        self.assertEqual("TrayNotify_v2.3.0.exe", result.asset_name)
        self.assertEqual("SHA256SUMS.txt", result.checksums_name)
        self.assertEqual(
            "https://example.invalid/TrayNotify_v2.3.0.exe", result.asset_url)
        self.assertEqual(
            "https://example.invalid/SHA256SUMS.txt", result.checksums_url)
        self.assertEqual("新增手动检查更新；修复托盘图标闪烁", result.summary)
        self.assertEqual(
            "https://github.com/janycode/nacos-tray/releases/tag/v2.3.0",
            result.release_url)

    def test_same_version_is_not_an_update(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.2.0")], CURRENT)

        self.assertEqual(update_check.STATUS_UP_TO_DATE, result.status)
        self.assertFalse(result.available)
        self.assertEqual("v2.2.0", result.latest_version)

    def test_older_release_is_not_a_downgrade_prompt(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.1.0")], CURRENT)

        self.assertEqual(update_check.STATUS_UP_TO_DATE, result.status)
        self.assertFalse(result.available)

    def test_prerelease_is_not_offered(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.3.0-rc1", prerelease=True)], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)
        self.assertIn("预发布", result.message)

    def test_draft_is_not_offered(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.3.0", draft=True)], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)
        self.assertIn("草稿", result.message)

    def test_invalid_tag_is_not_offered(self):
        result = update_check.evaluate_releases(
            [release(tag="nightly", assets=[])], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)
        self.assertIsNone(result.latest_version)
        self.assertIn("版本号", result.message)

    def test_missing_executable_asset_blocks_update(self):
        result = update_check.evaluate_releases(
            [release(assets=[asset("SHA256SUMS.txt")])], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)
        self.assertIn("缺少必需资产", result.message)

    def test_missing_checksums_asset_blocks_update(self):
        result = update_check.evaluate_releases(
            [release(assets=[asset("TrayNotify_v2.3.0.exe")])], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)

    def test_differently_named_executable_does_not_satisfy_contract(self):
        result = update_check.evaluate_releases(
            [release(assets=[asset("TrayNotify_v2.3.exe"),
                             asset("SHA256SUMS.txt")])],
            CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)

    def test_non_list_payload_is_not_updatable(self):
        result = update_check.evaluate_releases(
            {"tag_name": "v2.3.0"}, CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)

    def test_missing_download_url_blocks_update(self):
        for missing in ("TrayNotify_v2.3.0.exe", "SHA256SUMS.txt"):
            with self.subTest(missing=missing):
                assets = [
                    asset("TrayNotify_v2.3.0.exe"),
                    asset("SHA256SUMS.txt"),
                ]
                for item in assets:
                    if item["name"] == missing:
                        item.pop("browser_download_url", None)
                result = update_check.evaluate_releases(
                    [release(assets=assets)], CURRENT)

                self.assertEqual(
                    update_check.STATUS_NOT_UPDATABLE, result.status)
                self.assertFalse(result.available)
                self.assertEqual(
                    update_check.REASON_UNSAFE_ASSET_URL, result.reason)
                self.assertIn("HTTPS", result.message)

    def test_insecure_download_url_blocks_update(self):
        for url in ("http://example.invalid/TrayNotify_v2.3.0.exe",
                    "ftp://example.invalid/SHA256SUMS.txt",
                    "javascript:alert(1)",
                    "",
                    None,
                    42):
            with self.subTest(url=url):
                name = ("TrayNotify_v2.3.0.exe"
                        if "TrayNotify" in str(url) else "SHA256SUMS.txt")
                assets = [asset("TrayNotify_v2.3.0.exe"),
                          asset("SHA256SUMS.txt")]
                for item in assets:
                    if item["name"] == name:
                        item["browser_download_url"] = url
                result = update_check.evaluate_releases(
                    [release(assets=assets)], CURRENT)

                self.assertEqual(
                    update_check.STATUS_NOT_UPDATABLE, result.status)
                self.assertFalse(result.available)
                self.assertEqual(
                    update_check.REASON_UNSAFE_ASSET_URL, result.reason)


class HighestReleaseSelectionTests(unittest.TestCase):
    """票 03：从 Release 列表中按语义版本挑选最高正式版本。"""

    def test_draft_and_prerelease_do_not_outrank_highest_stable(self):
        payload = [
            release(tag="v9.9.9", draft=True),
            release(tag="v8.8.8", prerelease=True),
            release(tag="v2.3.0"),
        ]

        result = update_check.evaluate_releases(payload, CURRENT)

        self.assertEqual(update_check.STATUS_AVAILABLE, result.status)
        self.assertEqual("v2.3.0", result.latest_version)
        self.assertEqual("TrayNotify_v2.3.0.exe", result.asset_name)

    def test_backfilled_older_release_does_not_shadow_higher_version(self):
        # GitHub 列表按创建时间倒序，补发的旧版本会排在前面。
        payload = [release(tag="v2.2.1"), release(tag="v2.3.0")]

        result = update_check.evaluate_releases(payload, CURRENT)

        self.assertEqual(update_check.STATUS_AVAILABLE, result.status)
        self.assertEqual("v2.3.0", result.latest_version)

    def test_unparsable_tags_are_skipped_for_stable_versions(self):
        payload = [release(tag="nightly"), release(tag="v2.3.0")]

        result = update_check.evaluate_releases(payload, CURRENT)

        self.assertEqual(update_check.STATUS_AVAILABLE, result.status)
        self.assertEqual("v2.3.0", result.latest_version)

    def test_empty_release_list_is_not_updatable(self):
        result = update_check.evaluate_releases([], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertFalse(result.available)
        self.assertIsNone(result.latest_version)
        self.assertIn("Release", result.message)

    def test_only_drafts_are_not_updatable(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.3.0", draft=True)], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertEqual(update_check.REASON_DRAFT, result.reason)
        self.assertIn("草稿", result.message)

    def test_only_prereleases_are_not_updatable(self):
        result = update_check.evaluate_releases(
            [release(tag="v2.3.0-rc1", prerelease=True)], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertEqual(update_check.REASON_PRERELEASE, result.reason)
        self.assertIn("预发布", result.message)

    def test_only_unparsable_tags_are_not_updatable(self):
        result = update_check.evaluate_releases(
            [release(tag="nightly", assets=[])], CURRENT)

        self.assertEqual(update_check.STATUS_NOT_UPDATABLE, result.status)
        self.assertIsNone(result.latest_version)
        self.assertIn("版本号", result.message)

    def test_highest_stable_equal_to_current_is_up_to_date(self):
        payload = [release(tag="v2.3.0"), release(tag="v2.2.1")]

        result = update_check.evaluate_releases(payload, "v2.3.0")

        self.assertEqual(update_check.STATUS_UP_TO_DATE, result.status)
        self.assertEqual("v2.3.0", result.latest_version)


class CheckForUpdateTests(unittest.TestCase):
    def test_successful_check_returns_available_result(self):
        calls = []
        result = update_check.check_for_update(
            CURRENT, fetch=fake_fetch([release()], calls))

        self.assertEqual(update_check.STATUS_AVAILABLE, result.status)
        self.assertEqual(1, len(calls))
        self.assertEqual(CURRENT, calls[0]["version"])
        datetime.fromisoformat(result.checked_at)

    def test_network_failure_is_reported_without_raising(self):
        def broken_fetch(version, timeout=None):
            raise urllib.error.URLError("connection refused")

        result = update_check.check_for_update(CURRENT, fetch=broken_fetch)

        self.assertEqual(update_check.STATUS_ERROR, result.status)
        self.assertFalse(result.available)
        self.assertEqual(CURRENT, result.current_version)
        self.assertIsNone(result.latest_version)
        self.assertIn("网络", result.message)
        self.assertTrue(result.checked_at)

    def test_http_error_is_reported_with_status_code(self):
        def missing_fetch(version, timeout=None):
            raise urllib.error.HTTPError(
                "https://api.github.com", 404, "Not Found", {}, None)

        result = update_check.check_for_update(CURRENT, fetch=missing_fetch)

        self.assertEqual(update_check.STATUS_ERROR, result.status)
        self.assertIn("404", result.message)

    def test_malformed_payload_is_reported_as_parse_error(self):
        def garbled_fetch(version, timeout=None):
            raise ValueError("Expecting value: line 1 column 1 (char 0)")

        result = update_check.check_for_update(CURRENT, fetch=garbled_fetch)

        self.assertEqual(update_check.STATUS_ERROR, result.status)
        self.assertFalse(result.available)


class RequestTests(unittest.TestCase):
    def test_request_targets_official_repository_and_sends_user_agent(self):
        request = update_check.build_release_request(CURRENT)

        self.assertEqual(
            "https://api.github.com/repos/janycode/nacos-tray/releases"
            "?per_page=100",
            request.full_url)
        user_agent = request.get_header("User-agent")
        self.assertTrue(user_agent)
        self.assertIn("TrayNotify", user_agent)

    def test_result_carries_a_display_time(self):
        result = update_check.evaluate_releases([release()], CURRENT)

        self.assertRegex(result.checked_at, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


if __name__ == "__main__":
    unittest.main()