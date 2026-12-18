# -*- coding: utf-8 -*-
"""整章自動流程的選用步驟「冷讀審稿」：預設不跑、位置、併入勾選、失敗只略過、重跑真的重讀。"""
import os
import tempfile
import unittest
from unittest import mock

from studio import layout, pipeline, project, revision

TEXT = "# 第1章 開端\n\n林晚把玉珮丟進井裡，轉身就走。\n"
REL = layout.CANDIDATES + "/ch-0001.md"
FULL = [k for k, _ in pipeline.STEPS]


class _Job:
    def __init__(self, jid, status="done", error=""):
        self.id, self.status = jid, status
        self.events = ([{"kind": "error", "text": error}] if error else []) + [
            {"kind": "result", "usage": {"prompt_tokens": 1, "completion_tokens": 1}}, {"kind": "end"}]


class ColdStepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d, self.calls, self.cold_error = tmp.name, [], ""
        project.write_atomic(os.path.join(self.d, "book.json"), '{"format_version": 3, "title": "t", "lang": "zh-TW"}\n')
        for sub in (layout.CANDIDATES, layout.CHAPTER_CARDS, layout.MANUSCRIPT):
            os.makedirs(layout.path(self.d, sub), exist_ok=True)
        project.write_atomic(layout.path(self.d, layout.CHAPTER_CARDS, "ch-0001.md"),
                             "---\ntype: chapter-card\nchapter: 1\n---\n\n## 備註\n- 無\n")
        project.write_atomic(layout.path(self.d, REL), TEXT)

    def _launch(self, action, params, pid):
        self.calls.append((action, pid))
        n = len(self.calls)
        if action == "review_notes":
            rv = revision.normalize_review({"summary": "審查", "items": []}, TEXT)
            revision.save_review(self.d, 1, REL, TEXT, rv, "fake")
        elif action == "cold_read":
            if self.cold_error:
                return _Job("j%d" % n, "error", self.cold_error)
            rv = {"summary": "冷讀", "items": [{"severity": "建議修", "category": "冷讀", "quote": "", "located": False,
                                              "issue": "不懂為什麼丟", "suggestion": "補動作"}]}
            revision.save_cold(self.d, 1, REL, TEXT, rv, {"story": "丟玉珮", "confusions": [], "guesses": []}, "fake")
        elif action == "revise_notes":
            self.ids = params["ids"]
            revision.save_revision(self.d, 1, REL, TEXT, "開端", TEXT + "\n她的手在抖。\n", "", "", "fake")
        elif action == "accept":
            pass
        return _Job("j%d" % n)

    def _pipe(self, **kw):
        kw.setdefault("cold_read", True)
        hooks = {"launch": self._launch, "cancel": lambda j: None, "busy": lambda: False, "checker": None,
                 "style_check": lambda: False}
        return pipeline.Pipeline.create("b", self.d, hooks, 1, 1, "stop", None, "main", profile=kw.pop("profile", "fast"), **kw)

    def _run(self, p):
        with mock.patch.object(pipeline.Pipeline, "_s_accept", lambda self, no: "ok"), mock.patch.object(pipeline.time, "sleep"):
            p._run()
        return {s["key"]: (s["status"], s["note"]) for s in p.s["steps"]}

    def test_off_by_default_and_position(self):
        keys = lambda *a, **k: [x for x, _ in pipeline.steps_for(*a, **k)]
        self.assertNotIn("cold", FULL)
        self.assertEqual(keys("full"), FULL)
        for prof in ("full", "fast"):
            with_cold = keys(prof, True)
            self.assertEqual(with_cold[with_cold.index("review") + 1:with_cold.index("tick")], ["cold"])
            self.assertEqual([k for k in with_cold if k != "cold"], keys(prof))
        self.assertEqual(keys("turbo", True), ["write"])
        p = self._pipe(cold_read=False)
        self._run(p)
        self.assertNotIn("cold_read", [a for a, _ in self.calls])

    def test_old_state_files_stay_without_cold(self):
        state = pipeline.ensure_steps({"profile": "full", "steps": pipeline.new_steps("full")})
        self.assertEqual([s["key"] for s in state["steps"]], FULL)

    def test_cold_notes_are_ticked_and_revised(self):
        steps = self._run(self._pipe())
        self.assertEqual([a for a, _ in self.calls], ["review_notes", "cold_read", "revise_notes"])
        self.assertEqual(steps["cold"], ("done", "非刻意的落差 1 條"))
        self.assertEqual(self.ids, ["R1"])
        self.assertEqual(steps["apply"][0], "done")

    def test_failure_is_skipped_and_the_flow_goes_on(self):
        self.cold_error = "連不上模型"
        p = self._pipe()
        steps = self._run(p)
        self.assertEqual(p.s["status"], "done")
        self.assertEqual(steps["cold"][0], "skipped")
        self.assertIn("連不上模型", steps["cold"][1])

    def test_existing_cold_read_of_same_draft_is_reused(self):
        self._launch("cold_read", {}, "main")
        self.calls.clear()
        self._run(self._pipe())
        self.assertEqual([a for a, _ in self.calls], ["review_notes", "revise_notes"])

    def test_provider_follows_review_unless_given(self):
        self._run(self._pipe(step_providers={"review": "A"}))
        self.assertIn(("cold_read", "A"), self.calls)
        self.assertEqual(self._pipe(step_providers={"review": "A", "cold": "B"}).provider_for("cold"), "B")

    def test_rewind_to_cold_reads_again_but_keeps_review(self):
        p = self._pipe()
        self._run(p)
        p.s["status"] = "failed"
        p.step("accept")["status"] = "failed"
        # 重跑前先放一條一般審查意見，確認不會被冷讀的重跑清掉
        rv = revision.normalize_review({"summary": "審查", "items": [{"severity": "必須修", "issue": "矛盾", "suggestion": "改"}]}, TEXT)
        revision.save_review(self.d, 1, REL, TEXT, rv, "fake")
        self._launch("cold_read", {}, "main")
        p.rewind("cold")
        rec = revision.load_review(self.d, 1)
        self.assertEqual([x["issue"] for x in rec["items"]], ["矛盾"])
        self.assertNotIn("cold", rec)
        self.assertEqual(project.read_text(layout.path(self.d, REL)), TEXT)
        self.calls.clear()
        self._run(p)
        self.assertEqual([a for a, _ in self.calls], ["cold_read", "revise_notes"])
        self.assertEqual(len(self.ids), 2)

    def test_drop_cold_removes_a_cold_only_record(self):
        self._launch("cold_read", {}, "main")
        revision.drop_cold(self.d, 1)
        self.assertIsNone(revision.load_review(self.d, 1))
        revision.drop_cold(self.d, 1)


if __name__ == "__main__":
    unittest.main()
