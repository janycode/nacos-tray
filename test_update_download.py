import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import update_check
import update_download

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


def sums_text(payload, name=EXE_NAME):
    return hashlib.sha256(payload).hexdigest() + "  " + name + "\n"


class FakeResponse:
    """最小化 urllib 响应：支持 read/上下文管理与 Content-Length 截断。"""

    def __init__(self, payload, content_length=None, fail_after=None):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self.payload = payload
        self.position = 0
        self.fail_after = fail_after
        self.headers = {}
        length = len(payload) if content_length is None else content_length
        if length is not None:
            self.headers["Content-Length"] = str(length)

    def read(self, size=-1):
        if self.fail_after is not None and self.position >= self.fail_after:
            raise OSError("connection reset")
        if size is None or size < 0:
            size = len(self.payload) - self.position
        end = min(len(self.payload), self.position + size)
        if self.fail_after is not None:
            end = min(end, self.fail_after)
        chunk = self.payload[self.position:end]
        self.position = end
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeNetwork:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append(request.full_url)
        return self.responses[request.full_url]


class DownloadTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name) / "download"

    def network(self, exe_payload=b"new build", sums_payload=None,
                exe_length=None, sums_length=None):
        if sums_payload is None:
            sums_payload = sums_text(exe_payload)
        return FakeNetwork({
            SUMS_URL: FakeResponse(sums_payload, content_length=sums_length),
            EXE_URL: FakeResponse(exe_payload, content_length=exe_length),
        })


class DownloadSuccessTests(DownloadTestCase):
    def test_downloads_checksums_first_then_verifies_executable(self):
        payload = b"brand new build"
        network = self.network(exe_payload=payload)
        progress = []

        downloaded = update_download.download_assets(
            available_result(), str(self.directory), opener=network,
            progress=lambda phase, done, total: progress.append(
                (phase, done, total)))

        self.assertEqual([SUMS_URL, EXE_URL], network.calls)
        self.assertEqual(EXE_NAME, downloaded.asset_name)
        self.assertEqual(VERSION, downloaded.version)
        self.assertEqual(hashlib.sha256(payload).hexdigest(),
                         downloaded.sha256)
        self.assertEqual(payload,
                         Path(downloaded.exe_path).read_bytes())
        self.assertEqual(
            sums_text(payload),
            Path(downloaded.checksums_path).read_text(encoding="utf-8"))
        self.assertTrue(any(phase == "exe" for phase, _, _ in progress))
        self.assertTrue(any(phase == "checksums" for phase, _, _ in progress))

    def test_star_marker_and_crlf_checksums_are_parsed(self):
        payload = b"content"
        digest = hashlib.sha256(payload).hexdigest()
        network = self.network(
            exe_payload=payload,
            sums_payload=(digest.upper() + " *" + EXE_NAME + "\r\n"
                          + "0" * 64 + "  other.exe\r\n").encode("utf-8"))

        downloaded = update_download.download_assets(
            available_result(), str(self.directory), opener=network)

        self.assertEqual(digest, downloaded.sha256)
        self.assertTrue(Path(downloaded.exe_path).exists())


class DownloadFailureTests(DownloadTestCase):
    def test_checksum_mismatch_keeps_nothing(self):
        network = self.network(
            exe_payload=b"tampered",
            sums_payload=sums_text(b"expected").encode("utf-8"))

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                available_result(), str(self.directory), opener=network)

        self.assertEqual(update_download.REASON_HASH_MISMATCH,
                         caught.exception.reason)
        self.assertFalse(self.directory.exists())

    def test_missing_checksum_entry_fails_without_touching_executable(self):
        network = self.network(
            exe_payload=b"payload",
            sums_payload=sums_text(b"payload", name="other.exe").encode("utf-8"))

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                available_result(), str(self.directory), opener=network)

        self.assertEqual(update_download.REASON_CHECKSUMS_MISSING,
                         caught.exception.reason)
        self.assertEqual([SUMS_URL], network.calls)
        self.assertFalse(self.directory.exists())

    def test_malformed_checksums_file_is_rejected(self):
        for payload in (b"not a checksum line\n", b"", b"abc  " + EXE_NAME.encode()):
            with self.subTest(payload=payload):
                network = self.network(
                    sums_payload=payload)
                with self.assertRaises(update_download.DownloadError) as caught:
                    update_download.download_assets(
                        available_result(), str(self.directory),
                        opener=network)
                self.assertEqual(update_download.REASON_CHECKSUMS_INVALID,
                                 caught.exception.reason)
                self.assertFalse(self.directory.exists())

    def test_truncated_executable_is_rejected(self):
        network = self.network(
            exe_payload=b"0123456789",
            exe_length=100)

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                available_result(), str(self.directory), opener=network)

        self.assertEqual(update_download.REASON_INCOMPLETE,
                         caught.exception.reason)
        self.assertFalse(self.directory.exists())

    def test_interrupted_read_is_rejected(self):
        payload = b"0123456789"
        network = FakeNetwork({
            SUMS_URL: FakeResponse(sums_text(payload).encode("utf-8")),
            EXE_URL: FakeResponse(payload, fail_after=4),
        })

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                available_result(), str(self.directory), opener=network)

        self.assertEqual(update_download.REASON_NETWORK,
                         caught.exception.reason)
        self.assertFalse(self.directory.exists())

    def test_non_https_or_missing_url_never_reaches_network(self):
        network = FakeNetwork({})
        for change in ({"asset_url": "http://example.invalid/a.exe"},
                       {"checksums_url": ""},
                       {"checksums_url": None}):
            with self.subTest(change=change):
                result = replace(available_result(), **change)
                with self.assertRaises(update_download.DownloadError) as caught:
                    update_download.download_assets(
                        result, str(self.directory), opener=network)
                self.assertEqual(update_download.REASON_UNSAFE_URL,
                                 caught.exception.reason)
        self.assertEqual([], network.calls)
        self.assertFalse(self.directory.exists())

    def test_executable_name_must_match_the_checked_version(self):
        network = self.network()
        result = replace(available_result(),
                         asset_name="TrayNotify_v9.9.9.exe")

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                result, str(self.directory), opener=network)

        self.assertEqual(update_download.REASON_ASSET_MISMATCH,
                         caught.exception.reason)
        self.assertEqual([], network.calls)

    def test_cancellation_mid_download_cleans_partial_files(self):
        payload = b"x" * (3 * update_download.CHUNK_SIZE)
        network = self.network(exe_payload=payload)
        cancel = update_download.CancelToken()

        def progress(phase, done, total):
            if phase == "exe" and done >= update_download.CHUNK_SIZE:
                cancel.cancel()

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download.download_assets(
                available_result(), str(self.directory), opener=network,
                progress=progress, cancel=cancel)

        self.assertEqual(update_download.REASON_CANCELLED,
                         caught.exception.reason)
        self.assertFalse(self.directory.exists())


class AssetPathDefenseTests(DownloadTestCase):
    def test_invalid_latest_versions_never_reach_the_network(self):
        network = FakeNetwork({})
        for latest in ("../v2.3.0", "v2.3.0/../../evil", "v2.3", "latest", ""):
            with self.subTest(latest=latest):
                result = replace(available_result(), latest_version=latest)
                with self.assertRaises(update_download.DownloadError) as caught:
                    update_download.download_assets(
                        result, str(self.directory), opener=network)
                self.assertEqual(update_download.REASON_INVALID_VERSION,
                                 caught.exception.reason)
        self.assertEqual([], network.calls)
        self.assertFalse(self.directory.exists())

    def test_asset_names_with_path_parts_are_rejected(self):
        network = FakeNetwork({})
        names = ("../TrayNotify_v2.3.0.exe",
                 "sub/TrayNotify_v2.3.0.exe",
                 "sub\\TrayNotify_v2.3.0.exe",
                 "..\\evil.exe")
        for name in names:
            with self.subTest(name=name):
                result = replace(available_result(), asset_name=name)
                with self.assertRaises(update_download.DownloadError) as caught:
                    update_download.download_assets(
                        result, str(self.directory), opener=network)
                self.assertEqual(update_download.REASON_UNSAFE_ASSET_NAME,
                                 caught.exception.reason)
        self.assertEqual([], network.calls)
        self.assertFalse(self.directory.exists())
        self.assertFalse((self.directory.parent / "evil.exe").exists())
        self.assertFalse((self.directory.parent / "escape.exe").exists())

    def test_plain_asset_name_is_still_accepted(self):
        network = self.network()
        result = replace(available_result(),
                         asset_name=EXE_NAME)

        downloaded = update_download.download_assets(
            result, str(self.directory), opener=network)

        self.assertEqual(EXE_NAME, downloaded.asset_name)


class SharedOpenerTests(DownloadTestCase):
    def test_default_opener_is_exposed_by_update_check(self):
        network = self.network()
        calls = []

        def factory():
            calls.append(True)
            return network

        with patch.object(update_check, "system_opener", factory):
            downloaded = update_download.download_assets(
                available_result(), str(self.directory))

        self.assertTrue(calls)
        self.assertEqual([SUMS_URL, EXE_URL], network.calls)
        self.assertTrue(Path(downloaded.exe_path).exists())


class DownloadTaskTests(DownloadTestCase):
    def test_task_exposes_progress_and_ready_state(self):
        payload = b"a" * (2 * update_download.CHUNK_SIZE)
        network = self.network(exe_payload=payload)
        task = update_download.DownloadTask(
            available_result(), directory=str(self.directory), opener=network)

        task.run()

        state = task.snapshot()
        self.assertEqual(update_download.PHASE_READY, state.phase)
        self.assertEqual(len(payload), state.downloaded)
        self.assertEqual(len(payload), state.total)
        self.assertEqual(1.0, state.ratio)
        self.assertTrue(task.downloaded.exe_path)

    def test_task_reports_failure_reason(self):
        network = self.network(
            exe_payload=b"tampered",
            sums_payload=sums_text(b"expected").encode("utf-8"))
        task = update_download.DownloadTask(
            available_result(), directory=str(self.directory), opener=network)

        task.run()

        state = task.snapshot()
        self.assertEqual(update_download.PHASE_FAILED, state.phase)
        self.assertEqual(update_download.REASON_HASH_MISMATCH, state.reason)
        self.assertIn("SHA256", state.error)

    def test_task_can_be_cancelled_before_start(self):
        task = update_download.DownloadTask(
            available_result(), directory=str(self.directory),
            opener=self.network())

        task.cancel()
        task.run()

        state = task.snapshot()
        self.assertEqual(update_download.PHASE_CANCELLED, state.phase)
        self.assertFalse(self.directory.exists())


if __name__ == "__main__":
    unittest.main()