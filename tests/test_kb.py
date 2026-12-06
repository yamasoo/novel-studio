# -*- coding: utf-8 -*-
"""本書外部參考知識庫測試：本地建立／索引／檢索、Chat Studio 掛載與 Clone、開書與寫稿上下文注入。"""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from studio import context, kb, lang, layout, native_files, project


class TestBookKB(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.book = self.root / "fanfic-book"
        self.book.mkdir()
        (self.book / "bible").mkdir()
        (self.book / "outline" / "chapters").mkdir(parents=True)
        (self.book / "manuscript").mkdir()
        (self.book / "tracking").mkdir()
        project.write_atomic(str(self.book / layout.STORY_CORE), "# 故事核心\n\n米拉在霧港展開同人 IF 線。\n")
        project.write_atomic(str(self.book / layout.BOOK_OUTLINE), "# 全書大綱\n\n第一卷圍繞潮汐鐘樓事件。\n")
        project.write_atomic(str(self.book / layout.CHAPTER_CARDS / "ch-0001.md"), "# 第1章\n\n米拉拿著銀杉長弓巡邏北碼頭。\n")

    def tearDown(self):
        self._tmp.cleanup()

    def test_local_kb_index_search_and_context_injection(self):
        item = kb.create(str(self.book), "原著設定集")
        kb.add_upload(
            str(self.book), item["id"], "canon.md",
            ("# 米拉\n\n## 武器\n\n| 名稱 | 材質 |\n|---|---|\n| 銀杉長弓 | 北方銀杉木 |\n").encode("utf-8"),
        )
        st = kb.build_index(str(self.book), item["id"])
        self.assertEqual(st["files"], 1)
        self.assertGreaterEqual(st["chunks"], 1)

        hits = kb.search(str(self.book), "米拉的武器材質", top_k=3)
        self.assertTrue(hits and "北方銀杉木" in hits[0]["text"])

        # 開書／自由對話上下文自動注入
        chat_ctx, _, _ = context.for_chat(str(self.book), 4000, query="銀杉長弓")
        self.assertIn("北方銀杉木", chat_ctx)
        self.assertIn("本書設定", chat_ctx)

        # 寫章節上下文自動注入（priority 4）
        ch_ctx, _, _ = context.for_chapter(str(self.book), str(Path(__file__).resolve().parents[1] / "plugin"), 1, 8000, include_craft=False)
        self.assertIn("北方銀杉木", ch_ctx)

        # 停用後不注入
        kb.update(str(self.book), item["id"], {"enabled": False})
        title, block = kb.context_block(str(self.book), "銀杉長弓")
        self.assertEqual(block, "")

    def test_cs_mount_and_clone(self):
        # 模擬一個 Chat Studio 知識庫
        cs_root = self.root / "cs_kb"
        cs_item = cs_root / "demo-mistport"
        (cs_item / "files").mkdir(parents=True)
        (cs_item / "files" / "world.md").write_text("# 潮汐鐘樓\n\n港口中央的七層報時石塔。", encoding="utf-8")
        db = sqlite3.connect(str(cs_item / "index.sqlite"))
        db.execute("CREATE VIRTUAL TABLE chunks USING fts5(title_tokens, body_tokens, title UNINDEXED, text UNINDEXED, source UNINDEXED, file_path UNINDEXED)")
        db.execute(
            "INSERT INTO chunks VALUES (?,?,?,?,?,?)",
            (" ".join(kb.tokenize("潮汐鐘樓")), " ".join(kb.tokenize("港口中央的七層報時石塔")),
             "world.md › 潮汐鐘樓", "港口中央的七層報時石塔。", "上傳：world.md", "world.md"),
        )
        db.commit()
        db.close()
        (cs_item / "kb.json").write_text(json.dumps({
            "id": "demo-mistport", "name": "霧港物語設定集", "stats": {"files": 1, "chunks": 1, "indexed_at": 1},
        }, ensure_ascii=False), encoding="utf-8")

        listed = kb.list_cs_kbs(str(cs_root))
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], "demo-mistport")

        # 掛載（唯讀連結）
        mounted = kb.mount_cs_kb(str(self.book), "demo-mistport", str(cs_root))
        self.assertEqual(mounted["mode"], "cs_mount")
        hits = kb.search(str(self.book), "潮汐鐘樓", top_k=2)
        self.assertTrue(hits and "七層報時石塔" in hits[0]["text"])

        # Clone（獨立複製）
        cloned = kb.clone_cs_kb(str(self.book), "demo-mistport", str(cs_root))
        self.assertEqual(cloned["mode"], "local")
        self.assertIn("world.md", cloned["files"])

    def test_multilingual_kb_block_no_chinese_leak(self):
        item = kb.create(str(self.book), "Canon")
        kb.add_upload(str(self.book), item["id"], "en.md", b"# Guild\n\nThe Northern Watch guards the harbor.")
        kb.build_index(str(self.book), item["id"])
        title, block = kb.context_block(str(self.book), "Northern Watch", lang="en")
        self.assertIn("External Reference Knowledge Base", title)
        self.assertIn("Northern Watch", block)
        self.assertFalse(any("\u4e00" <= ch <= "\u9fff" for ch in title + block))


if __name__ == "__main__":
    unittest.main()
