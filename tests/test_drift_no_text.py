# -*- coding: utf-8 -*-
"""沒有正文的書：卷末體檢（/api/books/{id}/drift）不可 500（KeyError: 'range'）、報告給「沒有正文」訊息。"""
import os
import tempfile
import unittest
from unittest import mock

import app as app_mod  # noqa: F401  （import 時把 routers 的 _APP 綁好）
from studio import drift, layout
from studio.routers import books as books_router


def _w(d, rel, text):
    p = layout.path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class DriftNoTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = self.tmp.name
        self.book_id = "空書"
        self.book = os.path.join(self.lib, self.book_id)
        _w(self.book, "CLAUDE.md", "# 空書\n")
        _w(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n")

    def test_drift_reports_no_text_in_three_languages(self):
        info = drift.drift(self.book)
        self.assertEqual("沒有正文", info.get("error"))
        self.assertEqual("沒有正文，無法偵測", drift.report_md(self.book, info))
        self.assertEqual("No text yet, nothing to check", drift.report_md(self.book, info, lang="en"))
        self.assertEqual("本文がないため、チェックできません", drift.report_md(self.book, info, lang="ja"))
        self.assertEqual(["沒有正文，無法偵測"], drift.findings(info))

    def test_llm_pass_returns_error_instead_of_keyerror(self):
        info = drift.drift(self.book)
        res = drift.llm_pass({"id": "fake"}, self.book, info)
        self.assertEqual("沒有正文", res.get("error"))

    def test_drift_route_returns_200_shape_without_text(self):
        with mock.patch.dict(app_mod.CONFIG, {"library": self.lib}):
            res = books_router.drift_report(self.book_id, None, None, "zh-TW")
        self.assertIn("沒有正文", res["report"])
        self.assertEqual([], res["range"])
        self.assertEqual(1, res["count"])
        self.assertEqual(["沒有正文，無法偵測"], res["findings"])


if __name__ == "__main__":
    unittest.main()