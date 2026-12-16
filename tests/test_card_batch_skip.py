# -*- coding: utf-8 -*-
"""批次排章綱：一律略過既有章綱、只補缺；明確 overwrite 才重產；程式強制 status: draft（Block 1）。"""
import os
import tempfile
import unittest

from studio import layout, native_files, project, prompts


def _write(book, rel, text):
    p = layout.path(book, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _card(no, status="approved"):
    return ("---\ntype: chapter-card\nchapter: %d\ntitle: 章%d\nstatus: %s\n---\n\n# 第%d章 章%d\n\n## 情節點\n1. 舊\n"
            % (no, no, status, no, no))


def _blocks(*nos):
    out = []
    for n in nos:
        out.append("<<<檔案 outline/chapters/ch-%04d.md>>>\n%s<<<結束>>>" % (n, _card(n)))
    return "\n\n".join(out)


class _Base(unittest.TestCase):
    def _run(self, have, out, from_=1, to=3, overwrite=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        book = tmp.name
        _write(book, "CLAUDE.md", "# 測試\n")
        for n in have:
            _write(book, layout.CHAPTER_CARDS + "/ch-%04d.md" % n, _card(n))
        calls = []

        class _Job:
            status = "running"
            result = ""
            def ask(self, *a, **k):
                return prompts.pack("zh-TW")["gate_option_confirm"]
            def emit(self, *a, **k):
                pass
            def save(self):
                pass

        class _Ctx:
            def __init__(self):
                self.job = _Job()
                self.book = book
                self.prov = {"type": "openai", "max_output": 32768, "context_tokens": 32768}
                self.truncated = False
                self.plugin_dir = ""
                self.home = "."
                self.opts = {"cards_per_call": 1}
            def budget(self, n):
                return 8000
            def call(self, msgs, **kw):
                calls.append(msgs[-1]["content"] if isinstance(msgs, list) else msgs)
                return out
            def save_messages(self, *a, **k):
                pass

        ctx = _Ctx()
        native_files.run_chapter_cards(ctx, {"from": from_, "to": to, "overwrite": overwrite}, "sys")
        return book, ctx, calls

    def test_existing_skipped_and_only_missing_written_draft(self):
        book, ctx, calls = self._run([1], _blocks(2, 3))
        self.assertEqual(len(calls), 1)
        # 送給模型的任務只涵蓋缺的第 2～3 章
        self.assertIn("第2～3章", calls[0])
        self.assertIn("已略過", ctx.job.result)
        c1 = project.read_text(layout.path(book, layout.CHAPTER_CARDS + "/ch-0001.md"))
        self.assertIn("1. 舊", c1)                       # 既有章綱沒有被重產
        for n in (2, 3):
            t = project.read_text(layout.path(book, layout.CHAPTER_CARDS + "/ch-%04d.md" % n))
            fm, _ = project.split_frontmatter(t)
            self.assertEqual(fm.get("status"), "draft")  # 程式強制 draft（AI 寫 approved 也不算）
            self.assertTrue(fm.get("upstream_hash"))

    def test_all_existing_no_model_call(self):
        book, ctx, calls = self._run([1, 2, 3], _blocks(1, 2, 3))
        self.assertEqual(calls, [])
        self.assertIn("沒有重產", ctx.job.result)

    def test_overwrite_regenerates(self):
        book, ctx, calls = self._run([1, 2, 3], _blocks(1, 2, 3), overwrite=True)
        self.assertGreaterEqual(len(calls), 1)
        t = project.read_text(layout.path(book, layout.CHAPTER_CARDS + "/ch-0001.md"))
        self.assertIn("章1", t)

    def test_non_contiguous_missing_only(self):
        book, ctx, calls = self._run([2], _blocks(1, 3), from_=1, to=3)
        self.assertEqual(len(calls), 1)      # 先產總覽；模型一次吐完缺的 1、3 章就直接落盤
        t2 = project.read_text(layout.path(book, layout.CHAPTER_CARDS + "/ch-0002.md"))
        self.assertIn("1. 舊", t2)           # 第 2 章（既有）沒有被動到
        self.assertTrue(os.path.isfile(layout.path(book, layout.CHAPTER_CARDS + "/ch-0001.md")))
        self.assertTrue(os.path.isfile(layout.path(book, layout.CHAPTER_CARDS + "/ch-0003.md")))


if __name__ == "__main__":
    unittest.main()