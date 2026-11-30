"""Jenkins 卡片视图：一个 Job 一张卡片的平铺行为测试。

这些测试只覆盖可以在无 GUI 环境下验证的纯决策逻辑：
卡片顺序、标题（备注名/勿扰）、父路径副标题、明细行字段与空行隐藏。
"""
import unittest
from unittest.mock import patch

import config
import main
from main import TrayNotifyApp


def make_job(name, number=12, branch="main", timestamp=1_700_000_000,
             duration=60, building=False, success=True, failure=False,
             project="proj"):
    return {
        "name": name,
        "number": number,
        "branch": branch,
        "timestamp": timestamp,
        "duration": duration,
        "building": building,
        "success": success,
        "failure": failure,
        "project": project,
        "url": "https://jenkins.example/job/" + name.replace("/", "/job/"),
    }


def all_fields(**overrides):
    fields = dict(config.DEFAULT_JENKINS_CARD_FIELDS)
    fields.update(overrides)
    return fields


class FakeWidget(object):
    """记录 configure/grid/pack 调用的轻量控件替身。"""

    def __init__(self):
        self.calls = []
        self.text = None

    def configure(self, **kwargs):
        self.calls.append(("configure", kwargs))
        if "text" in kwargs:
            self.text = kwargs["text"]

    def grid(self, **kwargs):
        self.calls.append(("grid", kwargs))

    def grid_remove(self):
        self.calls.append(("grid_remove", None))

    def pack(self, **kwargs):
        self.calls.append(("pack", kwargs))

    def pack_forget(self):
        self.calls.append(("pack_forget", None))

    def called(self, name):
        return any(call[0] == name for call in self.calls)


def make_state():
    return {
        "dot": FakeWidget(),
        "title": FakeWidget(),
        "sub": FakeWidget(),
        "line": FakeWidget(),
        "detail1": FakeWidget(),
        "detail2": FakeWidget(),
        "sub_visible": True,
        "detail1_visible": True,
        "detail2_visible": True,
    }


class JenkinsCardViewTests(unittest.TestCase):
    def setUp(self):
        # main.COLORS 由主题在运行时填充；这里只为状态色提供最小替身。
        patcher = patch.dict(main.COLORS, {
            "online": "#00ff00",
            "offline": "#ff0000",
            "warning": "#ffaa00",
            "text_secondary": "#888888",
            "bg_card": "#ffffff",
            "bg_hover": "#eeeeee",
            "separator": "#cccccc",
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_app(self, jobs, notes=None, dnd=None, compact=False):
        app = object.__new__(TrayNotifyApp)
        app.jenkins_jobs = list(jobs)
        app.notes = {"jenkins": dict(notes or {})}
        app.dnd = {"jenkins": dict(dnd or {})}
        app.cfg = {}
        app._jenkins_cards_compact = compact
        return app

    # ---------- 顺序与搜索 ----------

    def test_flat_order_follows_jenkins_jobs(self):
        jobs = [
            make_job("folder/b", timestamp=300),
            make_job("folder/a", timestamp=200),
            make_job("top", timestamp=100),
        ]
        app = self.make_app(jobs)
        ordered, showing = app._jenkins_card_jobs("")
        self.assertEqual(["folder/b", "folder/a", "top"],
                         [job["name"] for job in ordered])
        self.assertEqual(3, showing)

    def test_search_matches_name_alias_project_and_branch(self):
        jobs = [
            make_job("folder/build-app", branch="release"),
            make_job("folder/test-app", branch="main"),
        ]
        app = self.make_app(jobs, notes={"folder/test-app": "测试任务"})
        self.assertEqual(["folder/build-app"],
                         [j["name"] for j in app._jenkins_card_jobs("build-app")[0]])
        self.assertEqual(["folder/test-app"],
                         [j["name"] for j in app._jenkins_card_jobs("测试任务")[0]])
        self.assertEqual(["folder/build-app"],
                         [j["name"] for j in app._jenkins_card_jobs("release")[0]])
        self.assertEqual([], app._jenkins_card_jobs("missing")[0])

    # ---------- 标题 ----------

    def test_title_prefers_alias_when_note_enabled(self):
        app = self.make_app([make_job("folder/my-job")],
                            notes={"folder/my-job": "我的任务"})
        display = app._jenkins_card_display_name(
            app.jenkins_jobs[0], all_fields(note=True))
        self.assertEqual("我的任务", display)

    def test_title_uses_last_segment_when_note_disabled(self):
        app = self.make_app([make_job("folder/my-job")],
                            notes={"folder/my-job": "我的任务"})
        display = app._jenkins_card_display_name(
            app.jenkins_jobs[0], all_fields(note=False))
        self.assertEqual("my-job", display)

    def test_title_falls_back_to_last_segment_without_alias(self):
        app = self.make_app([make_job("folder/my-job")])
        display = app._jenkins_card_display_name(
            app.jenkins_jobs[0], all_fields(note=True))
        self.assertEqual("my-job", display)

    def test_dnd_prefix_shown_only_when_enabled(self):
        job = make_job("folder/my-job")
        app = self.make_app([job], dnd={"folder/my-job": True})
        prefixed = app._jenkins_card_display_name(job, all_fields(dnd=True))
        plain = app._jenkins_card_display_name(job, all_fields(dnd=False))
        self.assertEqual("[勿扰] my-job", prefixed)
        self.assertEqual("my-job", plain)

    # ---------- 副标题 ----------

    def test_subtitle_is_parent_folder(self):
        app = self.make_app([make_job("folder/sub/my-job")])
        self.assertEqual("folder/sub", app._jenkins_card_parent(app.jenkins_jobs[0]))

    def test_top_level_job_has_no_subtitle(self):
        app = self.make_app([make_job("my-job")])
        self.assertEqual("", app._jenkins_card_parent(app.jenkins_jobs[0]))

    # ---------- 明细行 ----------

    def test_detail_lines_follow_field_switches(self):
        job = make_job("folder/my-job")
        app = self.make_app([job])
        line1, line2 = app._jenkins_card_detail_lines(
            job, all_fields(build=True, branch=True, start=True, end=True,
                             duration=True), compact=False)
        self.assertIn("#12", line1)
        self.assertIn("main", line1)
        self.assertEqual(3, len(line2.split("  ·  ")))

        line1, line2 = app._jenkins_card_detail_lines(
            job, all_fields(build=False, branch=False, start=False, end=False,
                             duration=False), compact=False)
        self.assertEqual("", line1)
        self.assertEqual("", line2)

    def test_empty_detail_lines_are_hidden(self):
        job = make_job("folder/my-job", number=0, branch="-", timestamp=0)
        app = self.make_app([job])
        state = make_state()
        app._update_jenkins_card(state, job, all_fields())
        self.assertFalse(state["detail1_visible"])
        self.assertFalse(state["detail2_visible"])
        self.assertTrue(state["detail1"].called("grid_remove"))

    def test_partial_detail_line_keeps_other_visible(self):
        job = make_job("folder/my-job", number=12, branch="-", timestamp=0)
        app = self.make_app([job])
        state = make_state()
        app._update_jenkins_card(
            state, job, all_fields(build=True, branch=True, start=False,
                                   end=False, duration=False))
        self.assertTrue(state["detail1_visible"])
        self.assertEqual("#12", state["detail1"].text)
        self.assertFalse(state["detail2_visible"])
        self.assertTrue(state["detail2"].called("grid_remove"))

    def test_compact_hides_second_detail_line(self):
        job = make_job("folder/my-job")
        app = self.make_app([job], compact=True)
        state = make_state()
        app._update_jenkins_card(state, job, all_fields())
        self.assertTrue(state["detail1_visible"])
        self.assertFalse(state["detail2_visible"])
        self.assertEqual("", state["detail2"].text)

    def test_top_level_card_hides_subtitle(self):
        app = self.make_app([make_job("my-job")])
        state = make_state()
        app._update_jenkins_card(state, app.jenkins_jobs[0], all_fields())
        self.assertFalse(state["sub_visible"])
        self.assertTrue(state["sub"].called("pack_forget"))

    def test_parent_card_shows_subtitle(self):
        app = self.make_app([make_job("folder/my-job")])
        state = make_state()
        state["sub_visible"] = False
        app._update_jenkins_card(state, app.jenkins_jobs[0], all_fields())
        self.assertTrue(state["sub_visible"])
        self.assertEqual("folder", state["sub"].text)
        self.assertTrue(state["sub"].called("pack"))


if __name__ == "__main__":
    unittest.main()
