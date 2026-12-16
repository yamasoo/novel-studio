# -*- coding: utf-8 -*-
"""批次修訂章綱（doc_revise_batch）：對選中的章綱產生修訂草稿（原檔不動）、only_stale 只挑上游已變更的。"""
import os
import re
import tempfile
import unittest

from studio import layout, native_files, project, revision, upstream


def _w(d, rel, text):
    p = layout.path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _card(no):
    return ("---\ntype: chapter-card\nchapter: %d\ntitle: 舊標題%d\nstatus: approved\n---\n\n# 第%d章 舊標題%d\n\n## 情節點\n1. 甲\n"
            % (no, no, no, no))


class _Job:
    def __init__(self):
        self.status = "running"
        self.result = ""
    def ask(self, *a, **k):
        return ""
    def emit(self, *a, **k):
        pass
    def save(self):
        pass


class _Ctx:
    def __init__(self, book):
        self.book = book
        self.job = _Job()
        self.prov = {"type": "openai", "max_output": 32768, "context_tokens": 32768, "id": "fake"}
        self.truncated = False
        self.plugin_dir = ""
        self.home = "."
        self.opts = {}
        self.calls = []
    def budget(self, n):
        return 8000
    def call(self, msgs, **kw):
        user = msgs[-1]["content"]
        m = re.search(r"ch-(\d{4})\.md", user)
        no = int(m.group(1)) if m else 1
        self.calls.append(no)
        return _card(no).replace("舊標題", "新標題") + "\n<<<匯報>>>\n依新設定調整。\n"
    def save_messages(self, *a, **k):
        pass


class _EnvelopeCtx(_Ctx):
    """模型誤用檔案區塊把修訂章綱包起來的版本。"""
    def call(self, msgs, **kw):
        base = super().call(msgs, **kw)
        no = self.calls[-1]
        rel = layout.CHAPTER_CARDS + "/ch-%04d.md" % no
        body, _sep, report = base.partition("<<<匯報>>>")
        return "<<<檔案 %s>>>\n%s\n<<<結束>>>\n<<<匯報>>>\n%s\n" % (rel, body.strip(), report.strip())


class CardReviseBatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = self.tmp.name
        _w(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 舊\n")
        _w(self.book, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n\n## 總覽\n\n- 主線\n")
        _w(self.book, layout.OUTLINE_VOLUME_ONE, "---\ntype: volume-outline\nchapter_range: [1, 10]\nstatus: approved\n---\n\n# 卷綱\n\n## 卷契約\n\n- 目標\n")
        _w(self.book, layout.CHARACTERS + "/林晚.md", "---\ntype: character\nname: 林晚\nstatus: canon\n---\n\n# 林晚\n\n## 一句話\n\n- 主角\n")
        for no in (1, 2, 3):
            _w(self.book, layout.CHAPTER_CARDS + "/ch-%04d.md" % no, _card(no))

    def test_batch_creates_revision_drafts_without_touching_cards(self):
        before = project.read_text(layout.path(self.book, layout.CHAPTER_CARDS + "/ch-0001.md"))
        ctx = _Ctx(self.book)
        native_files.run_doc_revise_batch(ctx, {"noses": [1, 2], "notes": "依新設定調整"}, "sys")
        self.assertEqual(sorted(ctx.calls), [1, 2])
        self.assertEqual(before, project.read_text(layout.path(self.book, layout.CHAPTER_CARDS + "/ch-0001.md")))
        for no in (1, 2):
            rec = revision.load_doc_revision(self.book, layout.CHAPTER_CARDS + "/ch-%04d.md" % no)
            self.assertIsNotNone(rec)
            self.assertIn("新標題", rec["new_text"])
        self.assertIsNone(revision.load_doc_revision(self.book, layout.CHAPTER_CARDS + "/ch-0003.md"))
        self.assertIn("章綱修訂草稿好了", ctx.job.result)
        self.assertIn("第1章", ctx.job.result)

    def test_only_stale_skips_clean_cards(self):
        for no in (1, 2, 3):
            upstream.stamp(self.book, layout.CHAPTER_CARDS + "/ch-%04d.md" % no)
        _w(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 作者改了\n")
        upstream.stamp(self.book, layout.CHAPTER_CARDS + "/ch-0003.md")   # 第 3 章重新對齊 → 乾淨
        ctx = _Ctx(self.book)
        native_files.run_doc_revise_batch(ctx, {"noses": [1, 2, 3], "only_stale": True}, "sys")
        self.assertEqual(sorted(ctx.calls), [1, 2])
        self.assertIn("上游沒有變更", ctx.job.result)
        self.assertIsNone(revision.load_doc_revision(self.book, layout.CHAPTER_CARDS + "/ch-0003.md"))

    def test_envelope_wrapped_revision_is_saved_clean(self):
        ctx = _EnvelopeCtx(self.book)
        native_files.run_doc_revise_batch(ctx, {"noses": [1], "notes": "依新設定調整"}, "sys")
        rec = revision.load_doc_revision(self.book, layout.CHAPTER_CARDS + "/ch-0001.md")
        self.assertIsNotNone(rec)
        self.assertIn("新標題", rec["new_text"])
        self.assertNotIn("<<<", rec["new_text"])

    def test_no_card_selected_gives_message(self):
        ctx = _Ctx(self.book)
        native_files.run_doc_revise_batch(ctx, {"noses": [99]}, "sys")
        self.assertEqual(ctx.calls, [])
        self.assertIn("沒有可以修訂的章綱", ctx.job.result)

    def test_empty_selection_is_rejected(self):
        ctx = _Ctx(self.book)
        with self.assertRaises(project.ProjectError):
            native_files.run_doc_revise_batch(ctx, {"noses": []}, "sys")


if __name__ == "__main__":
    unittest.main()