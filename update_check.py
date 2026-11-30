"""update_check.py - 官方 GitHub Release 的更新检查

只做“发现并描述更新”，不下载、不替换、不重启。票 03/04 复用这里的
版本解析、Release 解析、资产契约与结果模型。

约束：

- 固定查询官方仓库 janycode/nacos-tray 的最新稳定 Release。
- 语义版本比较；草稿、预发布、非法版本、缺少必需资产的 Release 不可更新。
- 必需资产严格为 ``TrayNotify_<tag>.exe`` 与 ``SHA256SUMS.txt``。
- 仅用标准库，``urllib`` 默认读取 Windows 系统代理。
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

REPOSITORY = "janycode/nacos-tray"
RELEASES_LATEST_API = (
    "https://api.github.com/repos/" + REPOSITORY + "/releases/latest")
CHECKSUMS_NAME = "SHA256SUMS.txt"
EXE_NAME_PREFIX = "TrayNotify_"
USER_AGENT_PREFIX = "TrayNotify-UpdateCheck"
DEFAULT_TIMEOUT = 8.0

# 检查结果状态：可用更新、已是最新、不可更新、检查失败
STATUS_AVAILABLE = "available"
STATUS_UP_TO_DATE = "up-to-date"
STATUS_NOT_UPDATABLE = "not-updatable"
STATUS_ERROR = "error"

# 不可更新/失败的具体原因
REASON_NOT_NEWER = "not-newer"
REASON_DRAFT = "draft"
REASON_PRERELEASE = "prerelease"
REASON_INVALID_VERSION = "invalid-version"
REASON_MISSING_ASSETS = "missing-assets"
REASON_UNSAFE_ASSET_URL = "unsafe-asset-url"
REASON_NETWORK = "network"
REASON_HTTP = "http"
REASON_PARSE = "parse"

SUMMARY_LIMIT = 160
_SEMVER = re.compile(r"^v?([0-9]+)\.([0-9]+)\.([0-9]+)$")
_BULLET = re.compile(r"^[-*+]\s+")
_DISPLAY_TIME = "%Y-%m-%d %H:%M:%S"


class InvalidVersion(ValueError):
    """版本号不是 vMAJOR.MINOR.PATCH 形式。"""


@dataclass(frozen=True)
class UpdateCheckResult:
    """一次更新检查的结论，供界面展示与后续票 03/04 复用。"""

    status: str
    current_version: str
    latest_version: Optional[str]
    checked_at: str
    reason: str = ""
    message: str = ""
    summary: str = ""
    release_url: str = ""
    asset_name: str = ""
    checksums_name: str = ""
    asset_url: str = ""
    checksums_url: str = ""

    @property
    def available(self):
        return self.status == STATUS_AVAILABLE


def parse_version(value):
    """把 ``vMAJOR.MINOR.PATCH``（也接受无 v 前缀）解析为三元组。"""
    if not isinstance(value, str):
        raise InvalidVersion("缺少版本号")
    match = _SEMVER.match(value.strip())
    if not match:
        raise InvalidVersion(
            "版本号不是 vMAJOR.MINOR.PATCH 形式：" + repr(value))
    return tuple(int(part) for part in match.groups())


def compare_versions(left, right):
    """按语义版本比较，返回 -1 / 0 / 1。"""
    left_parts = parse_version(left)
    right_parts = parse_version(right)
    if left_parts < right_parts:
        return -1
    if left_parts > right_parts:
        return 1
    return 0


def exe_name_for(tag):
    """Release 资产的严格命名：``TrayNotify_<tag>.exe``。"""
    return EXE_NAME_PREFIX + tag + ".exe"


def summarize_notes(body, limit=SUMMARY_LIMIT):
    """把 Release 说明提炼成一段摘要：去掉标题与列表符号，用分号连接。"""
    if not isinstance(body, str):
        return ""
    pieces = []
    for line in body.splitlines():
        text = line.strip()
        if not text or text.startswith("#") or set(text) <= set("-=*_ "):
            continue
        text = _BULLET.sub("", text)
        if text:
            pieces.append(text)
    summary = "；".join(pieces)
    if limit and len(summary) > limit:
        summary = summary[:limit] + "…"
    return summary


def _now_text():
    return datetime.now().strftime(_DISPLAY_TIME)


def _current_text(current_version):
    if isinstance(current_version, str):
        return current_version.strip()
    return ""


def secure_download_url(value):
    """仅接受非空 HTTPS 绝对地址；其余一律返回空串。

    下载器据此拒绝 http、缺失或畸形的 ``browser_download_url``。
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme.lower() != "https" or not parts.netloc:
        return ""
    return text


def _result(status, current_version, checked_at, latest_version=None,
            reason="", message="", summary="", release_url="",
            asset_name="", checksums_name="", asset_url="",
            checksums_url=""):
    return UpdateCheckResult(
        status=status,
        current_version=_current_text(current_version),
        latest_version=latest_version,
        checked_at=checked_at or _now_text(),
        reason=reason,
        message=message,
        summary=summary,
        release_url=release_url,
        asset_name=asset_name,
        checksums_name=checksums_name,
        asset_url=asset_url,
        checksums_url=checksums_url,
    )


def evaluate_release(payload, current_version, checked_at=None):
    """根据 GitHub Release JSON 判断是否有可安装的新版本。

    不访问网络；``current_version`` 非法时抛 :class:`InvalidVersion`。
    """
    stamp = checked_at or _now_text()
    parse_version(current_version)

    if not isinstance(payload, dict):
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            reason=REASON_INVALID_VERSION,
            message="无法识别 Release 信息，暂不可更新")

    tag = payload.get("tag_name")
    if payload.get("draft"):
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            reason=REASON_DRAFT,
            message="最新 Release 仍是草稿，暂不可更新")
    if payload.get("prerelease"):
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            reason=REASON_PRERELEASE,
            message="最新 Release 是预发布版本，暂不可更新")

    try:
        latest_parts = parse_version(tag)
    except InvalidVersion:
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            reason=REASON_INVALID_VERSION,
            message="最新 Release 的版本号无法识别，暂不可更新")
    latest_version = "v" + ".".join(str(part) for part in latest_parts)

    if compare_versions(tag, current_version) <= 0:
        return _result(
            STATUS_UP_TO_DATE, current_version, stamp,
            latest_version=latest_version,
            reason=REASON_NOT_NEWER,
            message="已是最新版本 " + _current_text(current_version))

    required = (exe_name_for(tag), CHECKSUMS_NAME)
    assets = {}
    for item in payload.get("assets") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            assets.setdefault(item["name"], item)
    missing = [name for name in required if name not in assets]
    if missing:
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            latest_version=latest_version,
            reason=REASON_MISSING_ASSETS,
            message="最新 Release " + tag + " 缺少必需资产（"
                    + "、".join(missing) + "），暂不可更新")

    asset_url = secure_download_url(assets[required[0]].get(
        "browser_download_url"))
    checksums_url = secure_download_url(assets[required[1]].get(
        "browser_download_url"))
    if not asset_url or not checksums_url:
        return _result(
            STATUS_NOT_UPDATABLE, current_version, stamp,
            latest_version=latest_version,
            reason=REASON_UNSAFE_ASSET_URL,
            message="最新 Release " + tag
                    + " 的下载地址缺失或不是 HTTPS，为了安全暂不可更新",
            asset_name=required[0],
            checksums_name=required[1])

    release_url = payload.get("html_url")
    return _result(
        STATUS_AVAILABLE, current_version, stamp,
        latest_version=latest_version,
        message="发现新版本 " + latest_version + "，当前版本 "
                + _current_text(current_version),
        summary=summarize_notes(payload.get("body")),
        release_url=release_url if isinstance(release_url, str) else "",
        asset_name=required[0],
        checksums_name=required[1],
        asset_url=asset_url,
        checksums_url=checksums_url)


def build_release_request(current_version):
    """构造查询最新稳定 Release 的请求，带 User-Agent 与 GitHub API 头。"""
    request = urllib.request.Request(RELEASES_LATEST_API)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header(
        "User-Agent", USER_AGENT_PREFIX + "/" + _current_text(current_version))
    return request


def system_opener():
    """用 ProxyHandler() 读取 Windows 系统代理设置后再访问网络。

    更新检查与更新下载共用这一实现，避免两处代理行为不一致。
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler()).open


def fetch_latest_release(current_version, timeout=DEFAULT_TIMEOUT, opener=None):
    """请求官方仓库的最新稳定 Release，返回解析后的 JSON。"""
    request = build_release_request(current_version)
    open_url = opener or system_opener()
    with open_url(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8"))


def _error_result(current_version, reason, message, checked_at=None):
    return _result(
        STATUS_ERROR, current_version, checked_at,
        reason=reason, message=message)


def error_result(current_version, message, reason=REASON_NETWORK):
    """构造失败结果，供调用方在不经过网络时也走同一套展示逻辑。"""
    return _error_result(current_version, reason, message)


def check_for_update(current_version, fetch=None, timeout=DEFAULT_TIMEOUT):
    """检查最新稳定 Release。

    从不抛异常：网络或解析失败时返回 ``STATUS_ERROR`` 结果，当前版本不变。
    """
    fetch = fetch or fetch_latest_release
    try:
        payload = fetch(current_version, timeout=timeout)
    except urllib.error.HTTPError as exc:
        code = getattr(exc, "code", 0)
        if code == 404:
            message = "GitHub 上未找到官方 Release（HTTP 404）"
        elif code == 403:
            message = "GitHub 拒绝了请求（HTTP 403），可能触发了访问频率限制"
        else:
            message = "GitHub 返回 HTTP " + str(code)
        return _error_result(current_version, REASON_HTTP, message)
    except urllib.error.URLError:
        return _error_result(
            current_version, REASON_NETWORK,
            "网络连接失败，请检查网络或代理设置")
    except TimeoutError:
        return _error_result(
            current_version, REASON_NETWORK,
            "网络连接超时，请稍后重试")
    except (ValueError, UnicodeDecodeError):
        return _error_result(
            current_version, REASON_PARSE,
            "无法解析 GitHub 返回的内容，请稍后重试")
    except Exception as exc:
        return _error_result(
            current_version, REASON_NETWORK,
            "检查更新失败：" + str(exc))

    try:
        return evaluate_release(payload, current_version)
    except InvalidVersion as exc:
        return _error_result(current_version, REASON_INVALID_VERSION, str(exc))