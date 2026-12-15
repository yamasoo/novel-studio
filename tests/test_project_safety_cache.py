# -*- coding: utf-8 -*-
"""Block 4：safe_path 符號連結逃逸防護與 overview 記憶體快取。"""
import os
import tempfile
import unittest
from unittest import mock

from studio import layout, project


def _write(book, rel, text):
    p = layout.path(book, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


CARD = '''---
type: chapter-card
status: draft
title: 開場
---

# 第1章 開場
'''


class SafePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = os.path.join(self.tmp.name, "book")
        os.makedirs(self.book)

    def test_normal_path_allowed_and_keeps_normpath(self):
        got = project.safe_path(self.book, "outline/chapters/ch-0001.md")
        self.assertEqual(got, os.path.normpath(os.path.join(self.book, "outline", "chapters", "ch-0001.md")))
        self.assertEqual(project.safe_path(self.book, "outline\\chapters\\ch-0001.md"), got)
        self.assertEqual(project.safe_path(self.book, "a/../b.md"),
                         os.path.normpath(os.path.join(self.book, "b.md")))

    def test_parent_traversal_rejected(self):
        for rel in ("../outside.txt", "outline/../../outside.txt", "..\\outside.txt",
                    "a/b/../../../outside.txt"):
            with self.assertRaises(project.ProjectError) as cm:
                project.safe_path(self.book, rel)
            self.assertEqual(str(cm.exception), "路徑超出書目錄")

    def test_symlink_dir_escape_rejected(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "passwd"), "w", encoding="utf-8") as f:
            f.write("secret")
        link = os.path.join(self.book, "link")
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            self.skipTest("此環境無法建立符號連結：%s" % e)
        with self.assertRaises(project.ProjectError):
            project.safe_path(self.book, "link/passwd")
        with self.assertRaises(project.ProjectError):
            project.safe_path(self.book, "link/not-there.txt")

    def test_symlink_file_escape_rejected(self):
        outside = os.path.join(self.tmp.name, "secret.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("secret")
        leak = os.path.join(self.book, "leak.md")
        inside = os.path.join(self.book, "inside.md")
        try:
            os.symlink(outside, leak)
            with open(inside, "w", encoding="utf-8") as f:
                f.write("ok")
            os.symlink(inside, os.path.join(self.book, "ok-link.md"))
        except (OSError, NotImplementedError) as e:
            self.skipTest("此環境無法建立符號連結：%s" % e)
        with self.assertRaises(project.ProjectError):
            project.safe_path(self.book, "leak.md")
        self.assertEqual(project.safe_path(self.book, "ok-link.md"),
                         os.path.normpath(os.path.join(self.book, "ok-link.md")))


class OverviewCacheTest(unittest.TestCase):
    def setUp(self):
        project.clear_overview_cache()
        self.addCleanup(project.clear_overview_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = os.path.join(self.tmp.name, "book")
        os.makedirs(self.book)
        _write(self.book, layout.CHAPTER_CARDS + "/ch-0001.md", CARD)

    def test_repeat_call_hits_cache_and_returns_deepcopy(self):
        orig = project.scan_chapters
        with mock.patch.object(project, "scan_chapters", side_effect=orig) as scan:
            first = project.overview(self.book)
            second = project.overview(self.book)
        self.assertEqual(scan.call_count, 1)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)
        self.assertIsNot(first["status_count"], second["status_count"])
        self.assertIsNot(first["alerts"], second["alerts"])
        # 呼叫端修改回傳值（app.py 會加鍵、插 alert）不能污染快取
        first["extra"] = 1
        first["status_count"]["草稿"] = 99
        first["alerts"].append({"level": "info", "kind": "外部改動"})
        third = project.overview(self.book)
        self.assertEqual(third, second)
        self.assertEqual(third["status_count"]["草稿"], 1)
        self.assertNotIn("extra", third)
        self.assertFalse(any(a.get("kind") == "外部改動" for a in third["alerts"]))

    def test_card_change_invalidates(self):
        first = project.overview(self.book)
        self.assertEqual(first["status_count"]["草稿"], 1)
        self.assertEqual(first["status_count"]["已確認"], 0)
        _write(self.book, layout.CHAPTER_CARDS + "/ch-0001.md",
               CARD.replace("status: draft", "status: approved").replace("title: 開場", "title: 退婚"))
        second = project.overview(self.book)
        self.assertEqual(second["status_count"]["草稿"], 0)
        self.assertEqual(second["status_count"]["已確認"], 1)
        self.assertEqual(second["chapters"], 1)
        self.assertEqual(second["next"]["title"], "退婚")

    def test_new_candidate_invalidates(self):
        first = project.overview(self.book)
        self.assertEqual(first["chapters"], 1)
        self.assertFalse(any(a.get("kind") == "候選稿" for a in first["alerts"]))
        _write(self.book, layout.CANDIDATES + "/ch-0002.md", "# 第2章 夜行\n\n候選稿內容。\n")
        second = project.overview(self.book)
        self.assertEqual(second["chapters"], 2)
        self.assertEqual(second["status_count"]["無章綱"], 1)
        self.assertTrue(any(a.get("kind") == "候選稿" and a.get("chapter") == 2 for a in second["alerts"]))

    def test_new_manuscript_invalidates_latest(self):
        first = project.overview(self.book)
        self.assertEqual(first["latest"], 0)
        self.assertEqual(first["written"], 0)
        _write(self.book, layout.MANUSCRIPT + "/ch-0002.md", "# 第2章 夜行\n\n正文內容。\n")
        second = project.overview(self.book)
        self.assertEqual(second["latest"], 2)
        self.assertEqual(second["written"], 1)
        self.assertTrue(any(a.get("kind") == "追蹤落後" for a in second["alerts"]))

    def test_cache_cap_evicts_oldest_and_clear(self):
        books = []
        for i in range(3):
            d = os.path.join(self.tmp.name, "book%d" % i)
            os.makedirs(d)
            books.append(d)
        with mock.patch.object(project, "_OVERVIEW_CACHE_MAX", 2):
            for d in books:
                project.overview(d)
        self.assertEqual(len(project._OVERVIEW_CACHE), 2)
        orig = project.scan_chapters
        with mock.patch.object(project, "scan_chapters", side_effect=orig) as scan:
            project.overview(books[0])      # 最舊的被丟掉 → 重算
            self.assertEqual(scan.call_count, 1)
            project.overview(books[2])      # 還在快取 → 不再掃
            self.assertEqual(scan.call_count, 1)
        project.clear_overview_cache()
        self.assertEqual(len(project._OVERVIEW_CACHE), 0)


if __name__ == "__main__":
    unittest.main()
