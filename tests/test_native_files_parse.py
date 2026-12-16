# -*- coding: utf-8 -*-
"""測試 native_files.parse_blocks / parse_appends 對檔案區塊標記的容錯解析。"""
import json
import os
import tempfile
import unittest

from studio import layout, migrate, native_files, project


class TestParseBlocks(unittest.TestCase):
    def test_standard_file_blocks(self):
        text = (
            "<<<檔案 CLAUDE.md>>>\n# 專案規則\n<<<結束>>>\n\n"
            "<<<檔案 bible/story-core.md>>>\n核心內容\n<<<結束>>>\n\n"
            "## 匯報\n已完成。"
        )
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(files, [("CLAUDE.md", "# 專案規則"), ("bible/story-core.md", "核心內容")])
        self.assertEqual(dels, [])
        self.assertEqual(report, "## 匯報\n已完成。")

    def test_bare_md_path_without_keyword(self):
        text = (
            "<<<CLAUDE.md>>>\n# 規則\n<<<結束>>>\n\n"
            "<<<bible/story-core.md>>>\n故事核心\n<<<結束>>>\n\n"
            "<<<bible/style.md>>>\n文風\n<<<結束>>>\n\n"
            "<<<追加 bible/glossary.md>>>\n| 名詞A | 人物 | 說明 | |\n<<<結束>>>\n\n"
            "## 匯報\nok"
        )
        files, dels, report = native_files.parse_blocks(text)
        appends = native_files.parse_appends(text)
        self.assertEqual(
            [p for p, _ in files],
            ["CLAUDE.md", "bible/story-core.md", "bible/style.md"],
        )
        self.assertEqual(dels, [])
        self.assertEqual(appends, [("bible/glossary.md", "| 名詞A | 人物 | 說明 | |")])
        self.assertEqual(report, "## 匯報\nok")

    def test_simplified_and_english_variants(self):
        text = (
            "<<<文件 CLAUDE.md>>>\nA\n<<<结束>>>\n"
            "<<<档案 bible/story-core.md>>>\nB\n<<<结束>>>\n"
            "<<<FILE bible/style.md>>>\nC\n<<<結束>>>\n"
            "<<<删除 bible/drafts/old.md>>>\n"
            "匯報文字"
        )
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(
            files,
            [("CLAUDE.md", "A"), ("bible/story-core.md", "B"), ("bible/style.md", "C")],
        )
        self.assertEqual(dels, ["bible/drafts/old.md"])
        self.assertEqual(report, "匯報文字")

    def test_delete_before_file_does_not_swallow_between(self):
        text = (
            "<<<刪除 bible/drafts/tmp.md>>>\n"
            "中間匯報\n"
            "<<<CLAUDE.md>>>\n正文\n<<<結束>>>"
        )
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(files, [("CLAUDE.md", "正文")])
        self.assertEqual(dels, ["bible/drafts/tmp.md"])
        self.assertEqual(report, "中間匯報")

    def test_non_md_bare_tag_is_ignored(self):
        text = "<<<文風>>>\n這不是檔案區塊\n<<<結束>>>\n保留文字"
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(files, [])
        self.assertEqual(dels, [])
        self.assertIn("<<<文風>>>", report)

    def test_missing_closer_does_not_swallow_next_file(self):
        text = (
            "<<<bible/style.md>>>\n前一檔內容\n"
            "<<<檔案 bible/story-core.md>>>\n後一檔內容\n<<<結束>>>\n\n"
            "## 匯報\n完成。"
        )
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(files, [("bible/style.md", "前一檔內容"), ("bible/story-core.md", "後一檔內容")])
        self.assertNotIn("後一檔內容", files[0][1])
        self.assertNotIn("<<<", files[0][1])
        self.assertNotIn("<<<", files[1][1])
        self.assertEqual(report, "## 匯報\n完成。")

    def test_closer_followed_by_report_text_on_same_line(self):
        text = (
            "<<<檔案 bible/a.md>>>\nA 內容\n<<<結束>>>報告開始\n"
            "<<<檔案 bible/b.md>>>\nB 內容\n<<<結束>>>\n"
        )
        files, dels, report = native_files.parse_blocks(text)
        self.assertEqual(files, [("bible/a.md", "A 內容"), ("bible/b.md", "B 內容")])
        self.assertNotIn("<<<", files[0][1])
        self.assertNotIn("報告開始", files[0][1])
        self.assertEqual(report, "報告開始")

    def test_apply_blocks_skips_content_with_residual_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, layout.BIBLE), exist_ok=True)
            target = layout.path(tmp, layout.STORY_CORE)
            content = ("---\ntype: story-core\n---\n\n# 故事核心\n"
                       "<<<檔案 bible/style.md>>>\n被吞進來的內容\n<<<結束>>>\n")
            done, skipped = native_files.apply_blocks(tmp, [(layout.STORY_CORE, content)], [])
            self.assertEqual(done, [])
            self.assertTrue(any("內容仍含檔案區塊標記" in s for s in skipped))
            self.assertFalse(os.path.exists(target))

    def test_apply_blocks_normalizes_v3_frontmatter_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "outline"), exist_ok=True)
            with open(os.path.join(tmp, "book.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema_version": 3, "title": "測試書", "lang": "zh-TW"}, fh)
            content = "---\nname: 全書大綱\nstatus: 已確認\n---\n\n# 全書大綱\n內容"
            done, skipped = native_files.apply_blocks(tmp, [(layout.BOOK_OUTLINE, content)], [])
            self.assertEqual(len(done), 1)
            self.assertEqual(skipped, [])
            saved = project.read_text(layout.path(tmp, layout.BOOK_OUTLINE))
            self.assertIn("status: approved", saved)
            self.assertFalse(migrate.needs_migration(tmp))


if __name__ == "__main__":
    unittest.main()
