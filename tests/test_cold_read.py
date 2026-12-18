# -*- coding: utf-8 -*-
"""冷讀審稿：第一次呼叫不能看到作者資料；結果併進審查紀錄且不互相蓋掉。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from studio import actions, context, layout, native, prompts, revision, runner

TEXT = "# 第3章 井邊\n\n林晚把玉珮丟進井裡，轉身就走。\n\n「妳會後悔的。」那人在背後說。\n"
REPORT = {"story": "林晚丟掉了玉珮。", "confusions": [{"quote": "「妳會後悔的。」那人在背後說。", "question": "說話的是誰？"}, "壞資料"],
          "guesses": ["那人可能是沈既白"], "ending": "玉珮有什麼用", "feeling": "困惑"}
COMPARE = {"summary": "動機沒有傳達到。", "items": [
    {"severity": "必須修", "quote": "林晚把玉珮丟進井裡，轉身就走。", "issue": "讀者不知道她為什麼丟", "suggestion": "補一個動作"},
    {"severity": "提醒", "quote": "", "issue": "說話的人不明", "suggestion": "點出身分"}]}
SECRETS = ("機密章綱", "機密真相", "機密時間線", "機密設定", "機密伏筆", "機密核心", "機密規則", "機密狀態")


def _write(book, rel, text):
    p = layout.path(book, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class _Job:
    status, result = "running", ""

    def __init__(self, book):
        self.book_dir, self.logs = book, []

    def emit(self, kind, **kw):
        if kind == "log":
            self.logs.append(kw["text"])


class _Ctx(native.Ctx):
    def __init__(self, book, outs):
        super().__init__(_Job(book), {"type": "openai", "max_output": 4096, "context_tokens": 32768, "id": "fake"}, ".", "", None)
        self.outs, self.calls = list(outs), []

    def call(self, msgs, **kw):
        self.calls.append(("\n".join(m["content"] for m in msgs), kw))
        o = self.outs.pop(0)
        return o if isinstance(o, str) else json.dumps(o, ensure_ascii=False)


class ColdReadTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.book = b = t.name
        prompts.set_lang("zh-TW")
        _write(b, "CLAUDE.md", "機密規則\n")
        for n, s in ((1, "第一章的事。"), (2, "第二章的事。")):
            _write(b, "manuscript/ch-%04d.md" % n, "# 第%d章\n\n%s\n" % (n, s))
        _write(b, "candidates/ch-0003.md", TEXT)
        _write(b, "outline/chapters/ch-0003.md", "---\ntype: chapter-card\nchapter: 3\n---\n## 情節點\n1. 機密章綱：林晚丟玉珮引沈既白現身\n")
        _write(b, layout.STORY_CORE, "機密核心\n")
        _write(b, layout.STATE_CARD, "機密狀態\n")
        _write(b, "bible/characters/林晚.md", "---\ntype: character\nname: 林晚\n---\n機密設定\n")
        _write(b, layout.READER_KNOWLEDGE if hasattr(layout, "READER_KNOWLEDGE") else context.READER_FILE,
               "| 編號 | 類型 | 內容 | 作者真相 | 種下章 | 回收章 | 相關角色 |\n|---|---|---|---|---|---|---|\n| R01 | 懸念 | 玉珮的來歷 | 機密真相 | 1 | | 林晚 |\n")
        _write(b, layout.TIMELINE, "| 編號 | 故事時間 | 章 | 實際發生 | 讀者目前知道 | 相關角色 |\n|---|---|---|---|---|---|\n| T01 | 夜 | 1 | 機密時間線 | 沒有 | 林晚 |\n")
        _write(b, layout.FORESHADOW if hasattr(layout, "FORESHADOW") else "tracking/foreshadowing.md",
               "| 編號 | 內容 | 狀態 |\n|---|---|---|\n| F001 | 機密伏筆 | 已埋 |\n")

    def run_cold(self, outs=(REPORT, COMPARE)):
        c = _Ctx(self.book, outs)
        native.act_cold_read(c, {"chapter": 3, "candidate": True})
        return c

    def test_first_call_sees_only_what_a_reader_has_read(self):
        c = self.run_cold()
        first, kw = c.calls[0]
        for s in SECRETS:
            self.assertNotIn(s, first)
        for s in ("第一章的事", "第二章的事", "林晚把玉珮丟進井裡"):
            self.assertIn(s, first)
        self.assertTrue(kw["isolated"])
        second = c.calls[1][0]
        for s in ("機密章綱", "機密真相", "機密時間線", "說話的是誰？"):
            self.assertIn(s, second)

    def test_all_book_languages_keep_author_data_out(self):
        for lang in ("en", "ja"):
            _write(self.book, "book.json", json.dumps({"schema_version": 3, "lang": lang, "language": lang}))
            prompts.set_lang(lang)
            first = self.run_cold().calls[0][0]
            for s in SECRETS:
                self.assertNotIn(s, first)
        prompts.set_lang("zh-TW")

    def test_result_is_saved_as_review_items_capped_at_should_fix(self):
        c = self.run_cold()
        rec = revision.load_review(self.book, 3)
        self.assertTrue(rec["cold_only"])
        self.assertEqual([x["severity"] for x in rec["items"]], ["建議修", "提醒"])
        self.assertTrue(all(x["category"] == "冷讀" and x["cold"] for x in rec["items"]))
        self.assertTrue(rec["items"][0]["located"])
        self.assertEqual(len(rec["cold"]["report"]["confusions"]), 1)
        self.assertIn("說話的是誰", c.job.result)
        self.assertIn("補一個動作", revision.notes_text(rec, ["R1"], ""))

    def _review(self, text=TEXT):
        rv = revision.normalize_review({"summary": "一般審查", "items": [{"severity": "必須修", "issue": "傷勢不見了", "suggestion": "補"}]}, text)
        return revision.save_review(self.book, 3, "candidates/ch-0003.md", text, rv, "fake")

    def test_cold_and_review_do_not_overwrite_each_other(self):
        self._review()
        self.run_cold()
        self.run_cold()                                   # 重跑只換掉舊的冷讀意見
        rec = revision.load_review(self.book, 3)
        self.assertEqual(rec["summary"], "一般審查")
        self.assertEqual([x["id"] for x in rec["items"]], ["R1", "R2", "R3"])
        self.assertNotIn("cold_only", rec)
        self._review()                                    # 重新審查也留著冷讀
        rec = revision.load_review(self.book, 3)
        self.assertEqual(len(rec["items"]), 3)
        self.assertIn("cold", rec)

    def test_changed_draft_drops_old_cold_result(self):
        self.run_cold()
        rec = self._review(TEXT + "\n新的一段。\n")
        self.assertNotIn("cold", rec)
        self.assertEqual(len(rec["items"]), 1)

    def test_no_gap_bad_json_and_empty_report(self):
        c = self.run_cold(["不是 JSON", REPORT, {"summary": "都讀到了", "items": []}])
        self.assertEqual(len(c.calls), 3)
        self.assertTrue(c.calls[1][1]["isolated"])
        self.assertIn("沒有發現非刻意的落差", c.job.result)
        with self.assertRaises(native.NativeError):
            self.run_cold([{"story": ""}])

    def test_missing_previous_chapter_is_reported(self):
        os.remove(layout.path(self.book, "manuscript/ch-0002.md"))
        self.assertTrue(any("前一章" in t for t in self.run_cold().job.logs))

    def test_claude_code_runs_outside_the_book_folder(self):
        seen = []

        def fake(cfg, prompt, system="", cwd=None, **kw):
            seen.append(cwd)
            return "{}", {}
        c = native.Ctx(_Job(self.book), {"type": "claude_code", "id": "claude_code"}, ".", "", None)
        with mock.patch.object(runner, "claude_print", fake):
            c.call([{"role": "user", "content": "x"}], isolated=True)
            c.call([{"role": "user", "content": "x"}])
        self.assertNotEqual(os.path.realpath(seen[0]), os.path.realpath(self.book))
        self.assertEqual(seen[1], self.book)
        self.assertIn("cold_read", runner.NATIVE_WITH_CLAUDE)

    def test_registered(self):
        self.assertIn("cold_read", native.HANDLERS)
        self.assertIn("cold_read", native.NATIVE_ACTIONS)
        self.assertEqual(actions.build("cold_read", {"chapter": 3}, "b")[0], "冷讀第3章")


if __name__ == "__main__":
    unittest.main()
