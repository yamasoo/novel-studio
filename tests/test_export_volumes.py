# -*- coding: utf-8 -*-
"""EPUB 依卷綱分卷匯出（卷扉頁與兩層目錄）測試。"""
import os
import tempfile
import unittest
import zipfile

from studio import export, layout, project


class ExportVolumesTest(unittest.TestCase):
    def _make_book(self, root):
        for sub in (layout.MANUSCRIPT, layout.VOLUMES_SUBDIR, layout.EXPORT):
            os.makedirs(layout.path(root, sub), exist_ok=True)
        project.write_atomic(layout.path(root, layout.VOLUMES_SUBDIR, "vol-01.md"),
                             "---\ntitle: 起點\nchapter_range: 1-2\n---\n# 第一卷\n")
        project.write_atomic(layout.path(root, layout.VOLUMES_SUBDIR, "vol-02.md"),
                             "---\ntitle: 轉折\nchapter_range: 3-4\n---\n# 第二卷\n")
        for n in range(1, 5):
            project.write_atomic(layout.path(root, layout.MANUSCRIPT, layout.chapter_md(n)),
                                 "# 第%d章 測試標題%d\n\n正文段落。\n" % (n, n))

    def test_epub_groups_by_volume_and_can_disable(self):
        with tempfile.TemporaryDirectory() as d:
            self._make_book(d)
            res = export.export(d, {"format": "epub", "items": ["text"], "group_volumes": True})
            epub_path = os.path.join(d, layout.EXPORT, res["file"])
            with zipfile.ZipFile(epub_path) as zf:
                names = set(zf.namelist())
                self.assertIn("OEBPS/text/v01.xhtml", names)
                self.assertIn("OEBPS/text/v02.xhtml", names)
                nav = zf.read("OEBPS/nav.xhtml").decode("utf-8")
                ncx = zf.read("OEBPS/toc.ncx").decode("utf-8")
                self.assertIn("第一卷　起點", nav)
                self.assertIn("第二卷　轉折", nav)
                self.assertIn('href="text/v01.xhtml"', nav)
                self.assertIn("<ol><li><a href=\"text/c0001.xhtml\">", nav)
                self.assertIn('src="text/v02.xhtml"', ncx)

            res2 = export.export(d, {"format": "epub", "items": ["text"], "group_volumes": False})
            epub_path2 = os.path.join(d, layout.EXPORT, res2["file"])
            with zipfile.ZipFile(epub_path2) as zf:
                names2 = set(zf.namelist())
                self.assertNotIn("OEBPS/text/v01.xhtml", names2)
                self.assertIn("OEBPS/text/c0001.xhtml", names2)


if __name__ == "__main__":
    unittest.main()
