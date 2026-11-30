"""Release contract checks for Tray Notify Tool.

This script is the single source of truth for the release contract enforced by
``.github/workflows/release.yml``:

- normalize version tags to ``vMAJOR.MINOR.PATCH``
- require the tag, ``APP_VERSION`` and the first ``CHANGELOG`` entry to agree
- require the release asset to be named ``TrayNotify_<tag>.exe``
- verify ``APP_VERSION`` and the first ``CHANGELOG`` entry without a tag
- generate and independently verify ``SHA256SUMS.txt``

Usage::

    python .github/scripts/release_contract.py check --tag v2.2.0
    python .github/scripts/release_contract.py check-version
    python .github/scripts/release_contract.py sha256 --output dist/SHA256SUMS.txt dist/TrayNotify_v2.2.0.exe
    python .github/scripts/release_contract.py verify dist/SHA256SUMS.txt
"""

import argparse
import ast
import hashlib
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[2]
CHECKSUM_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *](.+)$")


class ReleaseContractError(ValueError):
    """Raised when the release contract is not satisfied."""


def normalize_version(value):
    """Return the canonical ``vMAJOR.MINOR.PATCH`` form of ``value``.

    Accepts an optional ``refs/tags/`` prefix and an optional ``v`` prefix.
    Missing components are padded with zero; pre-release or build suffixes are
    rejected because stable releases only use plain numeric versions.
    """
    if value is None:
        raise ReleaseContractError("version is missing")
    text = str(value).strip()
    if text.startswith("refs/tags/"):
        text = text[len("refs/tags/"):]
    if text.startswith("v"):
        text = text[1:]
    parts = text.split(".")
    if not 1 <= len(parts) <= 3:
        raise ReleaseContractError(
            "version must have one to three numeric components: " + repr(value))
    numbers = []
    for part in parts:
        if not part.isdigit():
            raise ReleaseContractError(
                "version components must be numeric: " + repr(value))
        numbers.append(int(part))
    while len(numbers) < 3:
        numbers.append(0)
    return "v" + ".".join(str(number) for number in numbers)


def is_canonical_tag(tag):
    """Return True when ``tag`` is exactly ``vMAJOR.MINOR.PATCH``."""
    try:
        return tag == normalize_version(tag)
    except ReleaseContractError:
        return False


def check_changelog_entry(version, changelog):
    """Validate the first ``CHANGELOG`` entry against canonical ``version``.

    Returns the required ``exe_name``. Raises :class:`ReleaseContractError`
    when the entry is missing, has no items, names another version, or names
    another asset.
    """
    if not changelog:
        raise ReleaseContractError("CHANGELOG is empty")
    first = changelog[0]
    try:
        entry_version, exe_name, items = first
    except (TypeError, ValueError):
        raise ReleaseContractError(
            "first CHANGELOG entry must be (version, exe_name, items)")
    if not items:
        raise ReleaseContractError("first CHANGELOG entry has no items")
    if normalize_version(entry_version) != version:
        raise ReleaseContractError(
            "first CHANGELOG entry " + repr(entry_version)
            + " does not match " + version)

    expected_exe_name = "TrayNotify_" + version + ".exe"
    if exe_name != expected_exe_name:
        raise ReleaseContractError(
            "first CHANGELOG entry must name " + expected_exe_name
            + ", got " + repr(exe_name))
    return expected_exe_name


def check_version_contract(tag, app_version, changelog):
    """Validate that the tag, program version and first changelog entry agree.

    Returns a dict with the canonical ``version`` and the required
    ``exe_name``. Raises :class:`ReleaseContractError` on any mismatch.
    """
    if not is_canonical_tag(tag):
        raise ReleaseContractError(
            "release tag must be canonical vMAJOR.MINOR.PATCH, got " + repr(tag))

    try:
        normalized_app_version = normalize_version(app_version)
    except ReleaseContractError as exc:
        raise ReleaseContractError("APP_VERSION is invalid: " + str(exc))
    if normalized_app_version != tag:
        raise ReleaseContractError(
            "tag " + tag + " does not match APP_VERSION " + repr(app_version))

    exe_name = check_changelog_entry(tag, changelog)
    return {"version": tag, "exe_name": exe_name}


def check_app_version_contract(app_version, changelog):
    """Validate ``APP_VERSION`` against the first ``CHANGELOG`` entry.

    This is the tag-free contract used by pull request checks: the program
    version and the newest changelog entry must agree, and the entry must
    name ``TrayNotify_<version>.exe``.

    Returns a dict with the canonical ``version`` and the required
    ``exe_name``. Raises :class:`ReleaseContractError` on any mismatch.
    """
    try:
        version = normalize_version(app_version)
    except ReleaseContractError as exc:
        raise ReleaseContractError("APP_VERSION is invalid: " + str(exc))
    exe_name = check_changelog_entry(version, changelog)
    return {"version": version, "exe_name": exe_name}


def load_main_contract(main_path):
    """Read ``APP_VERSION`` and ``CHANGELOG`` literals from ``main.py``."""
    path = Path(main_path)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ReleaseContractError("cannot read " + str(path) + ": " + str(exc))

    app_version = None
    changelog = None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = {getattr(target, "id", "") for target in node.targets}
        try:
            if "APP_VERSION" in targets:
                app_version = ast.literal_eval(node.value)
            if "CHANGELOG" in targets:
                changelog = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            raise ReleaseContractError(
                "APP_VERSION and CHANGELOG must be plain literals in " + str(path))

    if app_version is None:
        raise ReleaseContractError("APP_VERSION not found in " + str(path))
    if not isinstance(app_version, str):
        raise ReleaseContractError("APP_VERSION must be a string in " + str(path))
    if changelog is None:
        raise ReleaseContractError("CHANGELOG not found in " + str(path))
    if not isinstance(changelog, list):
        raise ReleaseContractError("CHANGELOG must be a list in " + str(path))
    return app_version, changelog


def check_release(tag, main_path=None):
    """Validate the release contract for ``tag`` against ``main.py``."""
    app_version, changelog = load_main_contract(
        main_path if main_path is not None else ROOT / "main.py")
    return check_version_contract(tag, app_version, changelog)


def check_version_release(main_path=None):
    """Validate the tag-free version contract against ``main.py``."""
    app_version, changelog = load_main_contract(
        main_path if main_path is not None else ROOT / "main.py")
    return check_app_version_contract(app_version, changelog)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256sums(paths, output_path):
    """Write a standard ``sha256sum -c`` compatible checksum file."""
    files = [Path(path) for path in paths]
    if not files:
        raise ReleaseContractError("no files to checksum")

    entries = []
    seen = set()
    for file_path in files:
        if not file_path.is_file():
            raise ReleaseContractError("missing release asset: " + str(file_path))
        name = file_path.name
        if name in seen:
            raise ReleaseContractError("duplicate release asset name: " + name)
        seen.add(name)
        entries.append((sha256_file(file_path), name))
    entries.sort(key=lambda entry: entry[1].lower())

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8", newline="\n") as handle:
        for digest, name in entries:
            handle.write(digest + "  " + name + "\n")
    return entries


def verify_sha256sums(checksum_path):
    """Verify every file listed in ``checksum_path``; return verified names."""
    path = Path(checksum_path)
    if not path.is_file():
        raise ReleaseContractError("missing checksum file: " + str(path))

    errors = []
    verified = []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        match = CHECKSUM_LINE.match(line.strip())
        if not match:
            errors.append("line " + str(number) + ": invalid checksum line")
            continue
        expected, name = match.group(1).lower(), match.group(2).strip()
        target = path.parent / name
        if not target.is_file():
            errors.append(name + ": missing file")
            continue
        actual = sha256_file(target)
        if actual != expected:
            errors.append(
                name + ": SHA256 mismatch (expected " + expected
                + ", got " + actual + ")")
            continue
        verified.append(name)
    if not verified:
        errors.append("no checksums found in " + str(path))
    if errors:
        raise ReleaseContractError("; ".join(errors))
    return verified


def build_parser():
    parser = argparse.ArgumentParser(
        description="Tray Notify Tool release contract")
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser(
        "check", help="verify tag, APP_VERSION and CHANGELOG agree")
    check.add_argument(
        "--tag", default=os.environ.get("GITHUB_REF_NAME", "").strip(),
        help="release tag (defaults to GITHUB_REF_NAME)")
    check.add_argument(
        "--main", default=str(ROOT / "main.py"), help="path to main.py")

    check_version = subparsers.add_parser(
        "check-version",
        help="verify APP_VERSION and the first CHANGELOG entry agree")
    check_version.add_argument(
        "--main", default=str(ROOT / "main.py"), help="path to main.py")

    sha = subparsers.add_parser(
        "sha256", help="write SHA256SUMS.txt for release assets")
    sha.add_argument("--output", required=True, help="checksum file path")
    sha.add_argument("files", nargs="+", help="release assets to checksum")

    verify = subparsers.add_parser(
        "verify", help="verify files against a SHA256SUMS.txt")
    verify.add_argument("checksum", help="checksum file path")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "check":
            if not args.tag:
                raise ReleaseContractError(
                    "no tag provided (use --tag or GITHUB_REF_NAME)")
            result = check_release(args.tag, Path(args.main))
            print("release contract OK: " + result["version"]
                  + " -> " + result["exe_name"])
        elif args.command == "check-version":
            result = check_version_release(Path(args.main))
            print("version contract OK: " + result["version"]
                  + " -> " + result["exe_name"])
        elif args.command == "sha256":
            entries = write_sha256sums(args.files, args.output)
            print("wrote " + str(len(entries)) + " checksum(s) to " + args.output)
            for digest, name in entries:
                print(digest + "  " + name)
        else:
            verified = verify_sha256sums(args.checksum)
            print("verified " + str(len(verified)) + " checksum(s) in "
                  + args.checksum)
            for name in verified:
                print("  " + name)
    except ReleaseContractError as exc:
        print("release contract failed: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())