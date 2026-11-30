"""update_download.py - 下载并校验更新资产

只下载与检查结果严格匹配的资产：``TrayNotify_<tag>.exe`` 与
``SHA256SUMS.txt``。校验文件优先下载，然后流式下载 exe、计算 SHA256 并
与校验文件中的目标行比对。任何失败（URL 不安全、网络中断、截断、校验
缺失或不匹配、取消）都会删除临时目录，绝不触碰当前 exe。

仅用标准库；``urllib`` 默认读取 Windows 系统代理。
"""

import hashlib
import os
import re
import shutil
import tempfile
import threading
import urllib.request

import update_check

CHUNK_SIZE = 64 * 1024
DEFAULT_TIMEOUT = 30.0
USER_AGENT = "TrayNotify-Updater"
TEMP_PREFIX = "TrayNotifyUpdate-"

# 下载阶段
PHASE_IDLE = "idle"
PHASE_CHECKSUMS = "checksums"
PHASE_EXE = "exe"
PHASE_VERIFYING = "verifying"
PHASE_READY = "ready"
PHASE_FAILED = "failed"
PHASE_CANCELLED = "cancelled"

ACTIVE_PHASES = (PHASE_CHECKSUMS, PHASE_EXE, PHASE_VERIFYING)

# 失败原因，供界面与下一票复用
REASON_UNSAFE_URL = "unsafe-url"
REASON_ASSET_MISMATCH = "asset-mismatch"
REASON_NETWORK = "network"
REASON_INCOMPLETE = "incomplete"
REASON_CHECKSUMS_MISSING = "checksums-missing"
REASON_CHECKSUMS_INVALID = "checksums-invalid"
REASON_HASH_MISMATCH = "hash-mismatch"
REASON_CANCELLED = "cancelled"
REASON_IO = "io"
REASON_INVALID_VERSION = "invalid-version"
REASON_UNSAFE_ASSET_NAME = "unsafe-asset-name"

_CHECKSUMS_LINE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+\*?(.+)$")


class DownloadError(Exception):
    """下载或校验失败；``reason`` 是稳定的机器可读原因。"""

    def __init__(self, reason, message):
        Exception.__init__(self, message)
        self.reason = reason
        self.message = message


class CancelToken:
    """线程安全的取消信号，兼容 ``threading.Event`` 的 ``is_set``。"""

    def __init__(self):
        self._event = threading.Event()

    def cancel(self):
        self._event.set()

    def is_cancelled(self):
        return self._event.is_set()

    def is_set(self):
        return self._event.is_set()


class DownloadedUpdate(object):
    """校验通过的下载结果，路径位于专用临时目录。"""

    def __init__(self, directory, exe_path, checksums_path, asset_name,
                 version, sha256):
        self.directory = directory
        self.exe_path = exe_path
        self.checksums_path = checksums_path
        self.asset_name = asset_name
        self.version = version
        self.sha256 = sha256


class DownloadState(object):
    """下载任务的可轮询快照。"""

    def __init__(self, phase, downloaded=0, total=0, error="", reason="",
                 version="", directory=""):
        self.phase = phase
        self.downloaded = int(downloaded or 0)
        self.total = int(total or 0)
        self.error = error or ""
        self.reason = reason or ""
        self.version = version or ""
        self.directory = directory or ""

    @property
    def active(self):
        return self.phase in ACTIVE_PHASES

    @property
    def ratio(self):
        if self.phase == PHASE_READY:
            return 1.0
        if self.total <= 0:
            return 0.0
        return min(float(self.downloaded) / float(self.total), 1.0)


def download_directory(version):
    """每次下载使用独立的临时目录，成功后由助手清理。"""
    label = re.sub(r"[^0-9A-Za-z._-]+", "_", str(version or "update"))
    return os.path.join(
        tempfile.gettempdir(),
        TEMP_PREFIX + label + "-" + os.urandom(4).hex())


def _is_cancelled(cancel):
    if cancel is None:
        return False
    checker = getattr(cancel, "is_cancelled", None)
    if callable(checker):
        return bool(checker())
    checker = getattr(cancel, "is_set", None)
    if callable(checker):
        return bool(checker())
    return bool(getattr(cancel, "cancelled", False))


def _report(progress, phase, downloaded, total):
    if progress is None:
        return
    try:
        progress(phase, downloaded, total)
    except Exception:
        pass


def _content_length(response):
    headers = getattr(response, "headers", None)
    value = None
    if headers is not None:
        try:
            value = headers.get("Content-Length")
        except Exception:
            value = None
    if value is None:
        getter = getattr(response, "getheader", None)
        if callable(getter):
            try:
                value = getter("Content-Length")
            except Exception:
                value = None
    try:
        length = int(value)
    except (TypeError, ValueError):
        return None
    return length if length >= 0 else None


def _download_to(url, path, opener, cancel, progress, phase, timeout):
    if _is_cancelled(cancel):
        raise DownloadError(REASON_CANCELLED, "已取消更新下载")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_url = opener or update_check.system_opener()
    received = 0
    try:
        with open_url(request, timeout=timeout) as response:
            total = _content_length(response)
            with open(path, "wb") as handle:
                while True:
                    if _is_cancelled(cancel):
                        raise DownloadError(REASON_CANCELLED, "已取消更新下载")
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    _report(progress, phase, received, total or 0)
            if total is not None and received != total:
                raise DownloadError(
                    REASON_INCOMPLETE,
                    "下载不完整：收到 " + str(received) + " / "
                    + str(total) + " 字节，已放弃本次更新")
    except DownloadError:
        raise
    except OSError as exc:
        if isinstance(exc, (FileNotFoundError, PermissionError)):
            raise DownloadError(
                REASON_IO, "无法写入下载文件：" + str(exc))
        raise DownloadError(
            REASON_NETWORK, "下载中断：" + str(exc))
    except Exception as exc:
        raise DownloadError(
            REASON_NETWORK, "下载中断：" + str(exc))


def parse_checksums(text, filename):
    """严格解析 SHA256SUMS.txt 中目标文件的 SHA256。

    接受 ``<64 位十六进制>  <文件名>`` 与 ``<hash> *<文件名>`` 两种常见格式，
    空行与注释会被忽略。目标行缺失、文件没有任何可识别行都视为失败。
    """
    entries = {}
    recognized = 0
    for line in str(text).splitlines():
        text_line = line.strip()
        if not text_line or text_line.startswith("#"):
            continue
        match = _CHECKSUMS_LINE.match(text_line)
        if not match:
            continue
        recognized += 1
        digest, name = match.group(1).lower(), match.group(2).strip()
        if name:
            entries.setdefault(name, digest)
    if not recognized:
        raise DownloadError(
            REASON_CHECKSUMS_INVALID,
            "SHA256SUMS.txt 内容无法识别，已放弃本次更新")
    digest = entries.get(filename)
    if not digest:
        raise DownloadError(
            REASON_CHECKSUMS_MISSING,
            "SHA256SUMS.txt 中缺少 " + filename + " 的校验值，已放弃本次更新")
    return digest


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_plain_filename(name):
    """资产名必须是纯文件名，不能借路径分隔符逃出下载目录。"""
    if not isinstance(name, str):
        return False
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name:
        return False
    return name == os.path.basename(name)


def _validate_assets(result):
    latest = getattr(result, "latest_version", "") or ""
    asset_name = getattr(result, "asset_name", "") or ""
    checksums_name = getattr(result, "checksums_name", "") or ""
    try:
        parts = update_check.parse_version(latest)
    except update_check.InvalidVersion:
        raise DownloadError(
            REASON_INVALID_VERSION,
            "更新版本号不合法，已放弃本次更新")
    latest = "v" + ".".join(str(part) for part in parts)
    if not _is_plain_filename(asset_name):
        raise DownloadError(
            REASON_UNSAFE_ASSET_NAME,
            "更新资产名不是纯文件名，已拒绝本次更新")
    if (asset_name != update_check.exe_name_for(latest)
            or checksums_name != update_check.CHECKSUMS_NAME):
        raise DownloadError(
            REASON_ASSET_MISMATCH,
            "更新资产与最新版本不匹配，已放弃本次更新")
    asset_url = update_check.secure_download_url(
        getattr(result, "asset_url", ""))
    checksums_url = update_check.secure_download_url(
        getattr(result, "checksums_url", ""))
    if not asset_url or not checksums_url:
        raise DownloadError(
            REASON_UNSAFE_URL,
            "下载地址缺失或不是 HTTPS，已拒绝本次更新")
    return latest, asset_name, checksums_name, asset_url, checksums_url


def _cleanup(directory):
    shutil.rmtree(directory, ignore_errors=True)


def download_assets(result, directory, opener=None, cancel=None,
                    progress=None, timeout=DEFAULT_TIMEOUT):
    """下载并校验更新，失败时删除整个临时目录并抛 :class:`DownloadError`。"""
    latest, asset_name, checksums_name, asset_url, checksums_url = (
        _validate_assets(result))

    directory = os.path.abspath(str(directory))
    try:
        os.makedirs(directory, exist_ok=True)
        checksums_path = os.path.join(directory, checksums_name)
        _download_to(checksums_url, checksums_path, opener, cancel,
                     progress, PHASE_CHECKSUMS, timeout)
        with open(checksums_path, "r", encoding="utf-8-sig",
                  errors="replace") as handle:
            expected = parse_checksums(handle.read(), asset_name)

        exe_path = os.path.join(directory, asset_name)
        _download_to(asset_url, exe_path, opener, cancel,
                     progress, PHASE_EXE, timeout)
        _report(progress, PHASE_VERIFYING, 0, 0)
        actual = sha256_file(exe_path)
        if actual.lower() != expected:
            raise DownloadError(
                REASON_HASH_MISMATCH,
                "SHA256 校验失败：下载的文件与校验值不一致，已放弃本次更新")
        return DownloadedUpdate(
            directory=directory,
            exe_path=exe_path,
            checksums_path=checksums_path,
            asset_name=asset_name,
            version=latest,
            sha256=actual)
    except DownloadError:
        _cleanup(directory)
        raise
    except OSError as exc:
        _cleanup(directory)
        raise DownloadError(
            REASON_IO, "处理下载文件失败：" + str(exc))
    except Exception as exc:
        _cleanup(directory)
        raise DownloadError(
            REASON_NETWORK, "下载更新失败：" + str(exc))


class DownloadTask(object):
    """在后台线程执行 :func:`download_assets`，供界面轮询进度。"""

    def __init__(self, result, directory=None, opener=None,
                 timeout=DEFAULT_TIMEOUT):
        self.result = result
        self.directory = os.path.abspath(str(directory)) if directory else (
            download_directory(getattr(result, "latest_version", "")))
        self.opener = opener
        self.timeout = timeout
        self._token = CancelToken()
        self._lock = threading.Lock()
        self._thread = None
        self._downloaded = None
        self._state = DownloadState(
            PHASE_IDLE,
            version=getattr(result, "latest_version", "") or "",
            directory=self.directory)

    @property
    def downloaded(self):
        return self._downloaded

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def cancel(self):
        self._token.cancel()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def snapshot(self):
        with self._lock:
            return self._state

    def _set(self, state):
        with self._lock:
            self._state = state

    def run(self):
        version = getattr(self.result, "latest_version", "") or ""
        if self._token.is_cancelled():
            _cleanup(self.directory)
            self._set(DownloadState(
                PHASE_CANCELLED, reason=REASON_CANCELLED,
                error="已取消更新下载", version=version,
                directory=self.directory))
            return

        def progress(phase, downloaded, total):
            if phase == PHASE_CHECKSUMS:
                self._set(DownloadState(
                    PHASE_CHECKSUMS, version=version,
                    directory=self.directory))
            elif phase == PHASE_EXE:
                self._set(DownloadState(
                    PHASE_EXE, downloaded=downloaded, total=total,
                    version=version, directory=self.directory))
            elif phase == PHASE_VERIFYING:
                self._set(DownloadState(
                    PHASE_VERIFYING, downloaded=downloaded, total=total,
                    version=version, directory=self.directory))

        try:
            downloaded = download_assets(
                self.result, self.directory, opener=self.opener,
                cancel=self._token, progress=progress, timeout=self.timeout)
        except DownloadError as exc:
            phase = (PHASE_CANCELLED if exc.reason == REASON_CANCELLED
                     else PHASE_FAILED)
            self._set(DownloadState(
                phase, error=exc.message, reason=exc.reason,
                version=version, directory=self.directory))
            return
        except Exception as exc:
            _cleanup(self.directory)
            self._set(DownloadState(
                PHASE_FAILED, error="下载更新失败：" + str(exc),
                reason=REASON_NETWORK, version=version,
                directory=self.directory))
            return

        self._downloaded = downloaded
        size = os.path.getsize(downloaded.exe_path)
        self._set(DownloadState(
            PHASE_READY, downloaded=size, total=size,
            version=version, directory=self.directory))