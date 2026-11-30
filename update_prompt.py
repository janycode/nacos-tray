"""update_prompt.py - 自动更新检查的节奏、提示抑制与安装入口

纯标准库，不依赖 Tk、不访问网络：检查函数、时钟与状态文件路径都可注入，
便于在没有界面的单元测试中验证 24 小时节奏、稍后与跳过。

自动检查以“最近一次成功检查”为基准：首次启动或距上次成功满 24 小时后才
需要检查；失败不推进基准时间。提示状态（稍后截止时间、已跳过版本）
持久化到 ``.tray-notify`` 下的独立状态文件，重启后继续生效。

本模块只决定“是否检查、是否提示、如何交给执行器”，下载/校验/替换/重启
由后续票注入的安装器完成。
"""

import json
import os
import threading
import time
from dataclasses import dataclass

import update_check

AUTO_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
SNOOZE_SECONDS = 24 * 60 * 60
STATE_VERSION = 1

# 提示决策：无可提示、允许提示、稍后提醒中、已跳过当前版本
PROMPT_NONE = "none"
PROMPT_ALLOWED = "allowed"
PROMPT_SNOOZED = "snoozed"
PROMPT_SKIPPED = "skipped"

# 安装入口结果：已交给执行器、没有可用更新、执行器未接入、执行器失败
INSTALL_STARTED = "started"
INSTALL_UNAVAILABLE = "unavailable"
INSTALL_NOT_WIRED = "not-wired"
INSTALL_FAILED = "failed"


@dataclass
class UpdatePromptState:
    """跨重启保存的更新提示状态，时间均为 Unix 秒。"""

    last_success_at: float = 0.0
    snooze_until: float = 0.0
    skipped_version: str = ""


@dataclass
class UpdateCheckOutcome:
    """一次检查的结论与随后的提示决策。"""

    result: update_check.UpdateCheckResult
    prompt: str = PROMPT_NONE

    @property
    def should_prompt(self):
        return self.prompt == PROMPT_ALLOWED


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        return 0.0
    return value


class UpdateStateStore:
    """``update_state.json`` 的读写；损坏或缺失时回退到默认状态。"""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            raw = {}
        skipped = raw.get("skipped_version")
        return UpdatePromptState(
            last_success_at=_number(raw.get("last_success_at")),
            snooze_until=_number(raw.get("snooze_until")),
            skipped_version=skipped.strip() if isinstance(skipped, str) else "",
        )

    def save(self, state):
        """先写临时文件再替换，避免中途退出留下半个 JSON。"""
        path = os.path.abspath(str(self.path))
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        payload = {
            "state_version": STATE_VERSION,
            "last_success_at": state.last_success_at,
            "snooze_until": state.snooze_until,
            "skipped_version": state.skipped_version,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


class UpdateController:
    """自动检查节奏、提示抑制和安装入口的唯一协调者。

    ``check`` 接收当前版本并返回 :class:`update_check.UpdateCheckResult`；
    默认为真实网络检查。``clock`` 返回 Unix 秒，测试可注入假时钟。
    """

    def __init__(self, store, current_version, check=None, clock=None,
                 installer=None):
        self.store = store
        self.current_version = current_version
        self._check = check or update_check.check_for_update
        self._clock = clock or time.time
        self._installer = installer
        self.state = store.load()
        self.last_result = None
        self._checking = False
        self._check_lock = threading.Lock()

    # ---------- 时间与节奏 ----------

    def now(self):
        return float(self._clock())

    def seconds_until_auto_check(self, now=None):
        if self.state.last_success_at <= 0:
            return 0.0
        moment = self.now() if now is None else now
        remaining = (self.state.last_success_at
                     + AUTO_CHECK_INTERVAL_SECONDS - moment)
        return max(remaining, 0.0)

    def auto_check_due(self, now=None):
        return self.seconds_until_auto_check(now) <= 0.0

    # ---------- 检查 ----------

    @property
    def checking(self):
        with self._check_lock:
            return self._checking

    def begin_check(self):
        """抢占检查权；已有检查在跑时返回 False，保证同一时刻最多一个。"""
        with self._check_lock:
            if self._checking:
                return False
            self._checking = True
            return True

    def abort_check(self):
        """线程安全地放弃在途检查：不推进基准、不写状态、不产出结果。

        供后台线程在无法把结果交回主线程时兜底，避免卡住检查标志或从
        非 UI 线程写状态。
        """
        with self._check_lock:
            self._checking = False

    def finish_check(self, result):
        """结束一次检查，成功时推进 24 小时基准并持久化。"""
        with self._check_lock:
            self._checking = False
        moment = self.now()
        if result.status != update_check.STATUS_ERROR:
            self.state.last_success_at = moment
        self.last_result = result
        self._save()
        return UpdateCheckOutcome(
            result=result,
            prompt=self.prompt_decision(result, moment))

    def check_now(self):
        """同步执行一次检查；手动检查与自动检查共用并发保护。"""
        if not self.begin_check():
            return None
        try:
            result = self._check(self.current_version)
        except Exception as exc:
            result = update_check.error_result(self.current_version, str(exc))
        if not isinstance(result, update_check.UpdateCheckResult):
            result = update_check.error_result(
                self.current_version, "更新检查返回了无法识别的结果")
        return self.finish_check(result)

    def auto_check_now(self):
        """仅在 24 小时节奏到期时执行检查，否则返回 None。"""
        if not self.auto_check_due():
            return None
        return self.check_now()

    # ---------- 提示抑制 ----------

    def prompt_decision(self, result, now=None):
        if result is None or not result.available:
            return PROMPT_NONE
        moment = self.now() if now is None else now
        if self.state.snooze_until > moment:
            return PROMPT_SNOOZED
        skipped = self.state.skipped_version
        if skipped and result.latest_version:
            try:
                if update_check.compare_versions(
                        result.latest_version, skipped) <= 0:
                    return PROMPT_SKIPPED
            except update_check.InvalidVersion:
                pass
        return PROMPT_ALLOWED

    def snooze(self, now=None):
        """稍后提醒 24 小时；关闭提示与“稍后提醒”走同一入口。"""
        moment = self.now() if now is None else now
        self.state.snooze_until = moment + SNOOZE_SECONDS
        self._save()
        return self.state.snooze_until

    def dismiss_prompt(self, now=None):
        """直接关闭更新提示，按稍后提醒处理。"""
        return self.snooze(now)

    def skip(self, version, now=None):
        """跳过当前版本，直到出现更高的正式版本；同时清除稍后截止时间。"""
        self.state.skipped_version = str(version or "").strip()
        self.state.snooze_until = 0.0
        self._save()
        return self.state.skipped_version

    # ---------- 安装入口 ----------

    def set_installer(self, installer):
        """下一票接入下载/校验/替换/重启的明确入口。"""
        self._installer = installer

    def last_available(self):
        if self.last_result is not None and self.last_result.available:
            return self.last_result
        return None

    def request_install(self, result=None):
        """“立即更新”入口。未接入执行器时明确返回状态，不假装已更新。"""
        result = result if result is not None else self.last_available()
        if result is None or not result.available:
            return INSTALL_UNAVAILABLE, "当前没有可下载的更新。"
        if self._installer is None:
            return (INSTALL_NOT_WIRED,
                    "更新执行器尚未接入：本版本只检查更新，不会下载或替换程序。")
        try:
            self._installer(result)
        except Exception as exc:
            return INSTALL_FAILED, "启动更新失败：" + str(exc)
        latest = result.latest_version or ""
        return INSTALL_STARTED, "已开始准备更新 " + latest + "。"

    # ---------- 内部 ----------

    def _save(self):
        try:
            self.store.save(self.state)
        except Exception as exc:
            print("保存更新状态失败: " + str(exc))