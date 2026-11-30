import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / ".github" / "scripts" / "release_contract.py"

_spec = importlib.util.spec_from_file_location("release_contract", SCRIPT)
release_contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_contract)

# sha256(b"hello world"), an independent known-good value.
HELLO_WORLD_SHA256 = "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"


def changelog(version="v2.2.0", exe="TrayNotify_v2.2.0.exe"):
    return [(version, exe, ["initial release"])]


class NormalizeVersionTests(unittest.TestCase):
    def test_canonical_tag_is_unchanged(self):
        self.assertEqual("v2.2.0", release_contract.normalize_version("v2.2.0"))

    def test_missing_components_are_padded(self):
        self.assertEqual("v2.2.0", release_contract.normalize_version("v2.2"))
        self.assertEqual("v3.0.0", release_contract.normalize_version("3"))

    def test_tag_ref_and_prefix_are_stripped(self):
        self.assertEqual("v2.2.0", release_contract.normalize_version("refs/tags/2.2.0"))
        self.assertEqual("v2.2.0", release_contract.normalize_version("  v2.2.0  "))

    def test_prerelease_and_suffix_are_rejected(self):
        for value in ("v2.2.0-rc1", "v2.2.0+build5", "v2.2.0.1", "release-2.2.0", ""):
            with self.subTest(value=value):
                with self.assertRaises(release_contract.ReleaseContractError):
                    release_contract.normalize_version(value)


class VersionContractTests(unittest.TestCase):
    def test_matching_tag_and_version_return_strict_asset_name(self):
        result = release_contract.check_version_contract(
            "v2.2.0", "v2.2.0", changelog())
        self.assertEqual("v2.2.0", result["version"])
        self.assertEqual("TrayNotify_v2.2.0.exe", result["exe_name"])

    def test_tag_must_be_three_part_canonical(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_version_contract("v2.2", "v2.2.0", changelog())

    def test_program_version_mismatch_is_rejected(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_version_contract("v2.2.0", "v2.1.0", changelog())

    def test_first_changelog_entry_must_match_tag(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_version_contract(
                "v2.2.0", "v2.2.0", changelog("v2.1.0", "TrayNotify_v2.1.0.exe"))

    def test_empty_changelog_is_rejected(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_version_contract("v2.2.0", "v2.2.0", [])

    def test_exe_name_must_be_versioned_with_tag(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_version_contract(
                "v2.2.0", "v2.2.0", changelog("v2.2.0", "TrayNotify_v2.2.exe"))


class VersionOnlyContractTests(unittest.TestCase):
    def test_matching_app_version_and_changelog_return_strict_asset_name(self):
        result = release_contract.check_app_version_contract(
            "v2.2.0", changelog())
        self.assertEqual("v2.2.0", result["version"])
        self.assertEqual("TrayNotify_v2.2.0.exe", result["exe_name"])

    def test_changelog_version_mismatch_is_rejected(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_app_version_contract(
                "v2.2.0", changelog("v2.1.0", "TrayNotify_v2.1.0.exe"))

    def test_exe_name_must_be_versioned_with_app_version(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_app_version_contract(
                "v2.2.0", changelog("v2.2.0", "TrayNotify_v2.2.exe"))

    def test_empty_changelog_is_rejected(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_app_version_contract("v2.2.0", [])

    def test_missing_changelog_items_are_rejected(self):
        with self.assertRaises(release_contract.ReleaseContractError):
            release_contract.check_app_version_contract(
                "v2.2.0", [("v2.2.0", "TrayNotify_v2.2.0.exe", [])])

    def test_non_canonical_app_version_is_normalized(self):
        result = release_contract.check_app_version_contract(
            "2.2", [("v2.2.0", "TrayNotify_v2.2.0.exe", ["item"])])
        self.assertEqual("v2.2.0", result["version"])
        self.assertEqual("TrayNotify_v2.2.0.exe", result["exe_name"])


class RepositoryReleaseContractTests(unittest.TestCase):
    def current_tag(self):
        app_version, _changelog = release_contract.load_main_contract(
            ROOT / "main.py")
        return release_contract.normalize_version(app_version)

    def future_tag(self):
        tag = self.current_tag()
        major = int(tag[1:].split(".")[0]) + 1
        return "v" + str(major) + ".0.0"

    def test_repository_matches_its_declared_app_version(self):
        tag = self.current_tag()

        result = release_contract.check_release(tag, ROOT / "main.py")

        self.assertEqual(tag, result["version"])
        self.assertEqual("TrayNotify_" + tag + ".exe", result["exe_name"])

    def test_cli_accepts_the_current_tag_and_rejects_another(self):
        tag = self.current_tag()
        other = self.future_tag()

        accepted = subprocess.run(
            [sys.executable, str(SCRIPT), "check", "--tag", tag],
            cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(0, accepted.returncode, accepted.stderr)
        self.assertIn("TrayNotify_" + tag + ".exe", accepted.stdout)

        rejected = subprocess.run(
            [sys.executable, str(SCRIPT), "check", "--tag", other],
            cwd=str(ROOT), capture_output=True, text=True)
        self.assertNotEqual(0, rejected.returncode)
        self.assertIn(other, rejected.stderr)

    def test_cli_check_version_accepts_repository(self):
        tag = self.current_tag()

        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "check-version"],
            cwd=str(ROOT), capture_output=True, text=True)

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("TrayNotify_" + tag + ".exe", completed.stdout)

    def test_cli_check_version_rejects_mismatched_changelog(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "main.py"
            main.write_text(
                'APP_VERSION = "v9.9.9"\n'
                'CHANGELOG = [("v2.2.0", "TrayNotify_v2.2.0.exe", ["item"])]\n',
                encoding="utf-8")

            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "check-version",
                 "--main", str(main)],
                cwd=str(ROOT), capture_output=True, text=True)

            self.assertNotEqual(0, completed.returncode)
            self.assertIn("v9.9.9", completed.stderr)


class Sha256SumsTests(unittest.TestCase):
    def test_known_digest_is_written_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = tmp / "TrayNotify_v2.2.0.exe"
            exe.write_bytes(b"hello world")
            sums = tmp / "SHA256SUMS.txt"

            release_contract.write_sha256sums([exe], sums)

            self.assertEqual(
                HELLO_WORLD_SHA256 + "  TrayNotify_v2.2.0.exe\n",
                sums.read_text(encoding="utf-8"))
            self.assertEqual(
                ["TrayNotify_v2.2.0.exe"],
                release_contract.verify_sha256sums(sums))

    def test_tampered_file_fails_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = tmp / "TrayNotify_v2.2.0.exe"
            exe.write_bytes(b"hello world")
            sums = tmp / "SHA256SUMS.txt"
            release_contract.write_sha256sums([exe], sums)

            exe.write_bytes(b"tampered")

            with self.assertRaises(release_contract.ReleaseContractError):
                release_contract.verify_sha256sums(sums)

    def test_missing_file_fails_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = tmp / "TrayNotify_v2.2.0.exe"
            exe.write_bytes(b"hello world")
            sums = tmp / "SHA256SUMS.txt"
            release_contract.write_sha256sums([exe], sums)

            exe.unlink()

            with self.assertRaises(release_contract.ReleaseContractError):
                release_contract.verify_sha256sums(sums)

    def test_independent_cli_can_verify_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = tmp / "TrayNotify_v2.2.0.exe"
            exe.write_bytes(b"hello world")
            release_contract.write_sha256sums([exe], tmp / "SHA256SUMS.txt")

            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "verify", "SHA256SUMS.txt"],
                cwd=str(tmp), capture_output=True, text=True)

            self.assertEqual(0, completed.returncode, completed.stderr)
            self.assertIn("TrayNotify_v2.2.0.exe", completed.stdout)


if __name__ == "__main__":
    unittest.main()