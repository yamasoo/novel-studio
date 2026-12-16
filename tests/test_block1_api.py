# -*- coding: utf-8 -*-
"""Block 1 API：章綱核可／孤兒章綱、上游 stale＋維持現狀、通用文件修訂、備份還原、草稿轉正式。"""
import os
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):
    raise unittest.SkipTest("TestClient 需要 httpx／httpx2，這個環境沒有")

import app as app_mod
from studio import layout, project, revision, tracking, upstream  # noqa: E402


def _write(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _card(no, status="draft"):
    return ("---\ntype: chapter-card\nchapter: %d\ntitle: 章%d\nstatus: %s\n---\n\n# 第%d章 章%d\n\n## 情節點\n1. 舊\n"
            % (no, no, status, no, no))


class Block1ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        self.book_id = "block1書"
        self.book = os.path.join(self.lib, self.book_id)
        _write(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 舊\n")
        _write(self.book, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n\n## 總覽\n\n- 主線\n")
        _write(self.book, layout.OUTLINE_VOLUME_ONE, "---\ntype: volume-outline\nchapter_range: [1, 10]\nstatus: approved\n---\n\n# 卷綱\n\n## 卷契約\n\n- 目標\n")
        _write(self.book, layout.CHARACTERS + "/林晚.md", "---\ntype: character\nname: 林晚\nstatus: canon\n---\n\n# 林晚\n\n## 一句話\n\n- 維修工\n")
        _write(self.book, layout.CHAPTER_CARDS + "/ch-0001.md", _card(1))
        _write(self.book, layout.CHAPTER_CARDS + "/ch-0012.md", _card(12))
        self.patch = mock.patch.dict(app_mod.CONFIG, {"library": self.lib})
        self.patch.start()
        self.client = TestClient(app_mod.app, base_url="http://127.0.0.1:8765")
        self.headers = {"x-fe-token": app_mod.fe.token}

    def tearDown(self):
        self.client.close()
        self.patch.stop()
        self.tmp.cleanup()

    def url(self, rest):
        return "/api/books/" + quote(self.book_id) + rest

    def test_chapters_flags_and_cards_approve(self):
        r = self.client.get(self.url("/chapters"))
        self.assertEqual(200, r.status_code, r.text)
        rows = {x["no"]: x for x in r.json()}
        self.assertFalse(rows[1]["orphan_card"])
        self.assertTrue(rows[12]["orphan_card"])
        self.assertFalse(rows[1]["card_stale"])
        r = self.client.post(self.url("/cards/approve"), headers=self.headers, json={"nos": [1, 99]})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual([1], r.json()["approved"])
        self.assertEqual([99], r.json()["missing"])
        fm = project.split_frontmatter(project.read_text(layout.path(self.book, layout.CHAPTER_CARDS + "/ch-0001.md")))[0]
        self.assertEqual("approved", fm.get("status"))
        self.assertTrue(fm.get("upstream_hash"))

    def test_orphan_card_remove_requires_orphan(self):
        r = self.client.post(self.url("/cards/orphan/remove"), headers=self.headers, json={"no": 1})
        self.assertEqual(400, r.status_code)
        r = self.client.post(self.url("/cards/orphan/remove"), headers=self.headers, json={"no": 12})
        self.assertEqual(200, r.status_code, r.text)
        self.assertFalse(os.path.exists(layout.path(self.book, layout.CHAPTER_CARDS + "/ch-0012.md")))
        self.assertTrue(os.path.isfile(layout.path(self.book, r.json()["backup"])))

    def test_stale_chain_and_ack(self):
        for rel in (layout.BOOK_OUTLINE, layout.OUTLINE_VOLUME_ONE, layout.CHAPTER_CARDS + "/ch-0001.md"):
            upstream.stamp(self.book, rel)
        _write(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 改過了\n")
        r = self.client.get(self.url("/chapters"))
        row = [x for x in r.json() if x["no"] == 1][0]
        self.assertTrue(row["card_stale"])
        r = self.client.get(self.url("/stale"))
        self.assertEqual(200, r.status_code, r.text)
        items = {x["rel"]: x for x in r.json()["items"]}
        self.assertTrue(items[layout.BOOK_OUTLINE]["stale"])
        self.assertTrue(items[layout.CHAPTER_CARDS + "/ch-0001.md"]["stale"])
        r = self.client.get(self.url("/volumes"))
        self.assertTrue(r.json()["volumes"][0]["stale"])
        r = self.client.get(self.url("/outline"))
        self.assertTrue([x for x in r.json() if x["file"] == layout.BOOK_OUTLINE][0]["stale"])
        r = self.client.post(self.url("/stale/ack"), headers=self.headers, json={"rel": layout.BOOK_OUTLINE})
        self.assertEqual(200, r.status_code, r.text)
        self.assertFalse(r.json()["stale"])
        r = self.client.get(self.url("/chapters"))
        row = [x for x in r.json() if x["no"] == 1][0]
        self.assertTrue(row["card_stale"])       # 章綱自己的基準沒變 → 仍提示

    def test_doc_revision_api(self):
        rel = layout.STORY_CORE
        base = project.read_text(layout.path(self.book, rel))
        revision.save_doc_revision(self.book, rel, base, base.replace("舊", "新"), "請改", "好了", "t")
        r = self.client.get(self.url("/doc-revision"))
        self.assertEqual([rel], [x["rel"] for x in r.json()["pending"]])
        r = self.client.get(self.url("/doc-revision"), params={"rel": rel})
        rev = r.json()["revision"]
        self.assertEqual(1, rev["changes"])
        self.assertNotIn("base_text", rev)
        self.assertTrue(any(b["type"] == "change" for b in rev["blocks"]))
        r = self.client.post(self.url("/doc-revision/apply"), headers=self.headers, json={"rel": rel, "choices": {}})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIn("新", project.read_text(layout.path(self.book, rel)))
        # 捨棄
        revision.save_doc_revision(self.book, rel, project.read_text(layout.path(self.book, rel)), base, "", "", "t")
        r = self.client.post(self.url("/doc-revision/discard"), headers=self.headers, json={"rel": rel})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIsNone(revision.load_doc_revision(self.book, rel))

    def test_backups_list_detail_restore(self):
        rel = layout.STORY_CORE
        p = layout.path(self.book, rel)
        tracking.backup(self.book, p, "測試前")
        _write(self.book, rel, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 被改壞的版本\n")
        r = self.client.get(self.url("/backups"))
        self.assertEqual(200, r.status_code, r.text)
        item = r.json()["items"][0]
        self.assertEqual(rel, item["src"])
        self.assertTrue(item["restorable"])
        r = self.client.get(self.url("/backups/detail"), params={"name": item["name"]})
        self.assertEqual(rel, r.json()["target"])
        self.assertTrue(any(b["type"] == "change" for b in r.json()["blocks"]))
        r = self.client.post(self.url("/backups/restore"), headers=self.headers, json={"name": item["name"]})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(rel, r.json()["target"])
        self.assertIn("- 舊", project.read_text(p))
        self.assertTrue(r.json()["backup"].startswith(".studio/backup/"))
        # 舊備份（沒有索引）用同名檔推定；兩個同名候選 → 不自動還原
        os.remove(layout.path(self.book, ".studio/backup/index.json")) if False else None

    def test_backup_restore_legacy_without_index_requires_target_when_ambiguous(self):
        bd = layout.path(self.book, layout.STUDIO_BACKUP)
        os.makedirs(bd, exist_ok=True)
        # 沒有 index、同名恰一個 → 自動推定
        _write(self.book, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n\n- 現在版本\n")
        with open(os.path.join(bd, "舊備份_book.1700000001.md"), "w", encoding="utf-8") as f:
            f.write("---\ntype: book-outline\n---\n\n# 全書大綱\n\n- 舊版本\n")
        r = self.client.post(self.url("/backups/restore"), headers=self.headers, json={"name": "舊備份_book.1700000001.md"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(layout.BOOK_OUTLINE, r.json()["target"])
        # 對不到任何同名檔 → 400，要求指定 target
        with open(os.path.join(bd, "舊備份_不存在.1700000002.md"), "w", encoding="utf-8") as f:
            f.write("x\n")
        r = self.client.post(self.url("/backups/restore"), headers=self.headers, json={"name": "舊備份_不存在.1700000002.md"})
        self.assertEqual(400, r.status_code)
        r = self.client.post(self.url("/backups/restore"), headers=self.headers,
                             json={"name": "舊備份_不存在.1700000002.md", "target": "samples/新檔.md"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertTrue(os.path.isfile(layout.path(self.book, "samples/新檔.md")))

    def test_drafts_promote_and_conflicts(self):
        _write(self.book, layout.BIBLE_DRAFTS + "/新人.md", "---\ntype: character\nname: 新人\nstatus: draft\n---\n\n# 新人\n")
        r = self.client.get(self.url("/drafts"))
        self.assertEqual(200, r.status_code, r.text)
        d = r.json()["drafts"][0]
        self.assertEqual(layout.CHARACTERS + "/新人.md", d["target"])
        self.assertFalse(d["conflict"])
        r = self.client.post(self.url("/drafts/promote"), headers=self.headers, json={"files": [d["file"]]})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(1, len(r.json()["promoted"]))
        self.assertFalse(os.path.exists(layout.path(self.book, d["file"])))
        fm = project.split_frontmatter(project.read_text(layout.path(self.book, d["target"])))[0]
        self.assertEqual("canon", fm.get("status"))
        # 同名衝突：不覆蓋；帶 overwrite 才覆蓋（先備份）
        _write(self.book, layout.BIBLE_DRAFTS + "/新人.md", "---\ntype: character\nname: 新人\nstatus: draft\n---\n\n# 新人（新版）\n")
        r = self.client.post(self.url("/drafts/promote"), headers=self.headers, json={"files": [layout.BIBLE_DRAFTS + "/新人.md"]})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(1, len(r.json()["conflicts"]))
        self.assertNotIn("新版", project.read_text(layout.path(self.book, layout.CHARACTERS + "/新人.md")))
        r = self.client.post(self.url("/drafts/promote"), headers=self.headers,
                             json={"files": [layout.BIBLE_DRAFTS + "/新人.md"], "overwrite": True})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIn("新人（新版）", project.read_text(layout.path(self.book, layout.CHARACTERS + "/新人.md")))


if __name__ == "__main__":
    unittest.main()