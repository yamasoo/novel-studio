"""novel-studio 內建翻譯模組（ntrans）整合與寫作書增量同步測試。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from ntrans import glossary, router as ntrans_router, workspace


class TestNtransIntegration(unittest.TestCase):
    def test_incremental_sync_from_ns_book_preserves_translations(self):
        with TemporaryDirectory() as tmp:
            ns_book = Path(tmp) / "my_novel"
            (ns_book / "manuscript").mkdir(parents=True)
            (ns_book / "bible").mkdir(parents=True)
            (ns_book / "book.json").write_text(
                json.dumps({"title": "星塵航線", "lang": "zh-TW"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (ns_book / "manuscript" / "ch-0001.md").write_text(
                "# 第一章 啟程\n\n夜空無垠。\n\n飛船點火。\n",
                encoding="utf-8",
            )
            (ns_book / "bible" / "glossary.md").write_text(
                "| 名詞 | 譯名 | 備註 |\n| --- | --- | --- |\n| 星塵 | Stardust | 船名 |\n",
                encoding="utf-8",
            )
            (ns_book / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\nFAKE")

            trans_lib = Path(tmp) / "_translations"
            meta1 = ntrans_router._sync_ns_book(trans_lib, "my_novel", ns_book, direction="zh->en")
            self.assertEqual(meta1["title"], "星塵航線")
            self.assertEqual(meta1["cover_file"], "cover.png")
            self.assertEqual(len(meta1["chapters"]), 1)

            # 模擬已翻譯第一章第一段
            workspace.edit_paragraph(trans_lib, meta1["id"], "ch-0001", 1, "The night sky was boundless.")

            # 作者新寫了第二章，再次增量同步
            (ns_book / "manuscript" / "ch-0002.md").write_text(
                "# 第二章 躍遷\n\n引擎轟鳴。\n",
                encoding="utf-8",
            )
            meta2 = ntrans_router._sync_ns_book(trans_lib, "my_novel", ns_book)
            self.assertEqual(meta2["id"], meta1["id"])
            self.assertEqual(len(meta2["chapters"]), 2)

            # 確認舊章既有的譯文被完整保留，且術語表也已帶入
            ch1 = workspace.load_chapter(trans_lib, meta2["id"], "ch-0001")
            self.assertEqual(ch1["paragraphs"][0]["dst"], "The night sky was boundless.")
            bdir = workspace.safe_book_dir(trans_lib, meta2["id"])
            g = glossary.load(bdir)
            self.assertEqual(g[0]["src"], "星塵")

    def test_router_jobs_endpoint(self):
        router = ntrans_router.build_router(Path(__file__).resolve().parent.parent, lambda: "")
        jobs_route = next(r for r in router.routes if getattr(r, "path", "") == "/api/ntrans/jobs")
        self.assertEqual(jobs_route.endpoint(), {"jobs": []})


if __name__ == "__main__":
    unittest.main()
