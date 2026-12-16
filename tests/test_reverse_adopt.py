# -*- coding: utf-8 -*-
"""反推草稿的採用安全：章綱另存、逐檔三選、覆蓋先備份、卷綱檔名統一。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import project, reverse
from studio import layout  # noqa: E402

OLD_OUTLINE = """---
type: book-outline
---

# 全書大綱

## 總覽
- 作者核過的主線。

## 分卷
### 第一卷：開場
- 作者寫的卷。
"""

NEW_OUTLINE = """---
type: book-outline
---

# 全書大綱

## 總覽
- 從正文反推的主線。

## 分卷
### 第一卷：開場
- 反推寫的卷。
"""

OLD_VOL = """---
type: volume-outline
title: 開場
chapter_range: 第001章～第010章
---

# 卷綱：開場

## 卷契約
- 本卷賣點：作者版。
"""

NEW_VOL = OLD_VOL.replace("作者版", "反推版")

OLD_CARD = """---
type: chapter-card
chapter: 1
title: 大夜班
---

# 第1章 大夜班

## 章末鉤子
- 停在：作者定的鉤子。
"""

NEW_CARD = OLD_CARD.replace("作者定的鉤子", "反推的鉤子")

OLD_TERMS = """---
type: glossary
updated_through: 第001章
---

# 名詞表

| 名詞 | 類別 | 說明 | 注意 |
|---|---|---|---|
"""

NEW_TERMS = OLD_TERMS + "| 周遠 | 人名 | 維修技師 | |\n| 晨星號 | 船艦 | 補給船 | |\n"

OLD_FS = """---
type: foreshadowing
updated_through: 第001章
---

# 伏筆總表

| 編號 | 內容 |
|---|---|
| F001 | 作者寫的伏筆 |
"""

NEW_FS = OLD_FS.replace("作者寫的伏筆", "反推的伏筆")

OLD_CHAR = """---
type: character
name: 周遠
status: canon
---

# 周遠

## 一句話
作者寫的設定。

## 作者專屬
只有作者知道的事。
"""

NEW_CHAR = """---
type: character
name: 周遠
status: draft
---

# 周遠

## 一句話
從正文反推的一句話。

## 作者專屬
只有作者知道的事。

## 新段落
反推多出來的段落。
"""

NEW_CORE = """---
type: story-core
---

# 故事核心

## 一句話鉤子
反推的核心。
"""


def _write(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(root, rel):
    return project.read_text(os.path.join(root, *rel.split("/")))


def _draft(root, rel, text):
    _write(os.path.join(root, ".studio", "reverse", "drafts"), rel, text)


class ReverseAdoptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = os.path.join(self.tmp.name, "test-book")
        _write(self.book, "outline/book.md", OLD_OUTLINE)
        _write(self.book, "outline/volumes/vol-01.md", OLD_VOL)
        _write(self.book, "outline/chapters/ch-0001.md", OLD_CARD)
        _write(self.book, "tracking/foreshadowing.md", OLD_FS)
        _write(self.book, "bible/characters/周遠.md", OLD_CHAR)
        _draft(self.book, "outline/book.md", NEW_OUTLINE)
        _draft(self.book, "outline/volumes/vol-01.md", NEW_VOL)
        _draft(self.book, "outline/chapters/ch-0001.md", NEW_CARD)
        _draft(self.book, "tracking/foreshadowing.md", NEW_FS)
        _draft(self.book, "bible/characters/周遠.md", NEW_CHAR)
        _draft(self.book, "bible/story-core.md", NEW_CORE)

    def tearDown(self):
        self.tmp.cleanup()

    def test_chapter_cards_merge_into_formal(self):
        r = reverse.adopt(self.book, "章綱")
        txt = _read(self.book, "outline/chapters/ch-0001.md")
        self.assertIn("作者定的鉤子", txt)             # 既有內容不被覆蓋
        self.assertIn("反推的鉤子", txt)               # 不同內容列進衝突段
        self.assertIn("從正文反推（未併入，請核對）", txt)
        self.assertEqual(r["merged"], 1)
        self.assertEqual(r["adopted"], 1)
        self.assertFalse(os.path.isfile(os.path.join(self.book, "outline", "chapters", "_reverse", "ch-0001.md")))
        self.assertFalse(os.path.isfile(os.path.join(self.book, ".studio", "reverse", "drafts", "outline", "chapters", "ch-0001.md")))

    def test_outline_default_merges_existing(self):
        r = reverse.adopt(self.book, "大綱")
        self.assertEqual(r["merged"], 2)
        self.assertEqual(r["adopted"], 2)
        b = _read(self.book, "outline/book.md")
        v = _read(self.book, "outline/volumes/vol-01.md")
        self.assertIn("作者核過的主線。", b)
        self.assertIn("從正文反推的主線。", b)         # 衝突列檔尾
        self.assertIn("作者版", v)
        self.assertIn("反推版", v)
        self.assertFalse(os.path.isfile(os.path.join(self.book, ".studio", "reverse", "drafts", "outline", "book.md")))

    def test_replace_backs_up_before_overwriting(self):
        r = reverse.adopt(self.book, "大綱", mode="replace", files=["outline/book.md"])
        self.assertEqual(r["adopted"], 1)
        self.assertEqual(r["backed_up"], 1)
        self.assertEqual(len(r["backups"]), 1)
        bak = os.path.join(self.book, *layout.parts(layout.STUDIO_BACKUP), r["backups"][0])
        self.assertTrue(os.path.isfile(bak))
        self.assertEqual(OLD_OUTLINE, project.read_text(bak))
        got = _read(self.book, "outline/book.md")
        self.assertIn("從正文反推的主線。", got)
        fm = project.split_frontmatter(got)[0]
        self.assertEqual(fm.get("status"), "canon")
        self.assertTrue(fm.get("upstream_hash"))
        # 只處理指定的那一份
        self.assertTrue(os.path.isfile(os.path.join(self.book, ".studio", "reverse", "drafts", "outline", "volumes", "vol-01.md")))

    def test_settings_merge_never_drops_author_text(self):
        r = reverse.adopt(self.book, "設定")
        text = _read(self.book, "bible/characters/周遠.md")
        self.assertIn("作者寫的設定。", text)
        self.assertIn("只有作者知道的事。", text)
        self.assertEqual(r["merged"], 1)
        self.assertGreater(r["conflicts"], 0)
        self.assertIn("從正文反推（未併入，請核對）", text)
        self.assertEqual(1, r["backed_up"])
        core = _read(self.book, "bible/story-core.md")
        self.assertIn("反推的核心。", core)
        self.assertEqual("canon", project.split_frontmatter(core)[0].get("status"))   # 新建 → canon

    def test_glossary_table_merges_rows(self):
        """名詞表是表格：merge 改成逐列統合（新鍵追加、不覆蓋既有列）。"""
        _write(self.book, "bible/glossary.md", OLD_TERMS)
        _draft(self.book, "bible/glossary.md", NEW_TERMS)
        r = reverse.adopt(self.book, "設定", files=["bible/glossary.md"])
        text = _read(self.book, "bible/glossary.md")
        self.assertIn("周遠", text)
        self.assertIn("晨星號", text)
        self.assertEqual(r["adopted"], 1)
        self.assertEqual(r["merged"], 1)
        self.assertEqual(r["backed_up"], 1)
        self.assertEqual(OLD_TERMS, project.read_text(os.path.join(self.book, *layout.parts(layout.STUDIO_BACKUP), r["backups"][0])))

    def test_glossary_merge_keeps_existing_row_and_lists_conflict(self):
        _write(self.book, "bible/glossary.md", OLD_TERMS + "| 周遠 | 人名 | 作者版 | |\n")
        _draft(self.book, "bible/glossary.md", NEW_TERMS)
        r = reverse.adopt(self.book, "設定", mode="merge", files=["bible/glossary.md"])
        text = _read(self.book, "bible/glossary.md")
        self.assertIn("| 周遠 | 人名 | 作者版 |", text)     # 既有列不被覆蓋
        self.assertIn("晨星號", text)                    # 新鍵追加
        self.assertIn("從正文反推（未併入，請核對）", text)
        self.assertEqual(r["conflicts"], 1)

    def test_glossary_keeps_when_keep_is_chosen(self):
        _write(self.book, "bible/glossary.md", OLD_TERMS)
        _draft(self.book, "bible/glossary.md", NEW_TERMS)
        r = reverse.adopt(self.book, "設定", mode="keep", files=["bible/glossary.md"])
        self.assertEqual(r["kept"], 1)
        self.assertEqual(OLD_TERMS, _read(self.book, "bible/glossary.md"))

    def test_plan_defaults_everything_to_merge(self):
        _write(self.book, "bible/glossary.md", OLD_TERMS)
        _draft(self.book, "bible/glossary.md", NEW_TERMS)
        plan = {x["rel"]: x["default_mode"] for x in reverse.plan_group(self.book, "設定")}
        self.assertEqual(plan["bible/glossary.md"], "merge")
        self.assertEqual(plan["bible/characters/周遠.md"], "merge")

    def test_volume_draft_lands_on_volume_file(self):
        """舊版中文檔名的卷綱草稿（卷綱_第一卷.md）由移轉工具改名，這裡只看正式檔名直接落地。"""
        r = reverse.adopt(self.book, "大綱", mode="replace", files=["outline/volumes/vol-01.md"])
        self.assertEqual(r["adopted"], 1)
        got = _read(self.book, "outline/volumes/vol-01.md")
        self.assertIn("反推版", got)
        self.assertEqual(project.split_frontmatter(got)[0].get("status"), "canon")
        self.assertEqual(r["targets"][0]["dst"], "outline/volumes/vol-01.md")

    def test_render_outline_uses_numbered_volume_file(self):
        _outline, vfiles = reverse.render_outline({}, [{"卷名": "開場", "起": 1, "訖": 10}], [])
        self.assertEqual(["outline/volumes/vol-01.md"], [rel for rel, _ in vfiles])

    def test_plan_group_similarity_and_defaults(self):
        plan = {x["rel"]: x for x in reverse.plan_group(self.book, "大綱")}
        vol = plan["outline/volumes/vol-01.md"]
        self.assertEqual(vol["target"], "outline/volumes/vol-01.md")
        self.assertEqual(vol["default_mode"], "merge")
        self.assertEqual(vol["chars_old"], len(OLD_VOL))
        self.assertEqual(vol["chars_new"], len(NEW_VOL))
        self.assertLess(vol["similarity"], 1.0)

        # 完全相同 → 1.0；完全不同 → 接近 0
        _draft(self.book, "outline/volumes/vol-01.md", OLD_VOL)
        plan = {x["rel"]: x for x in reverse.plan_group(self.book, "大綱")}
        self.assertEqual(plan["outline/volumes/vol-01.md"]["similarity"], 1.0)
        _draft(self.book, "outline/volumes/vol-01.md", "\n".join("第%d行：完全不同的內容" % i for i in range(20)) + "\n")
        plan = {x["rel"]: x for x in reverse.plan_group(self.book, "大綱")}
        self.assertLess(plan["outline/volumes/vol-01.md"]["similarity"], 0.2)

        chapter = reverse.plan_group(self.book, "章綱")[0]
        self.assertTrue(chapter["exists"])
        self.assertEqual(chapter["target"], "outline/chapters/ch-0001.md")
        self.assertEqual(chapter["default_mode"], "merge")

    def test_diff_group_compares_against_formal_card(self):
        d = reverse.diff_group(self.book, "章綱", "outline/chapters/ch-0001.md")
        self.assertEqual(d["old_rel"], "outline/chapters/ch-0001.md")
        self.assertTrue(any(b["type"] == "change" for b in d["blocks"]))

    def test_legacy_two_argument_call_and_bad_mode(self):
        r = reverse.adopt(self.book, "追蹤")          # 舊呼叫：只有兩個參數
        txt = _read(self.book, "tracking/foreshadowing.md")
        self.assertIn("作者寫的伏筆", txt)             # 既有內容不被覆蓋
        self.assertIn("反推的伏筆", txt)               # 衝突另列檔尾
        self.assertEqual(r["merged"], 1)
        with self.assertRaises(project.ProjectError):
            reverse.adopt(self.book, "章綱", mode="copy")
        with self.assertRaises(project.ProjectError):
            reverse.adopt(self.book, "大綱", mode="keep", files=["outline/不存在.md"])

    def test_new_card_created_in_formal_with_written_status(self):
        _draft(self.book, "outline/chapters/ch-0002.md", NEW_CARD.replace("chapter: 1", "chapter: 2"))
        r = reverse.adopt(self.book, "章綱", files=["outline/chapters/ch-0002.md"])
        p = os.path.join(self.book, "outline", "chapters", "ch-0002.md")
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(r["adopted"], 1)
        fm = project.split_frontmatter(project.read_text(p))[0]
        self.assertEqual(fm.get("status"), "written")

    def test_ja_book_merge_conflict_does_not_trigger_v3_migration(self):
        """日文書反推採用 merge 產生衝突段時，標題應為日文，不會被書架誤判為需要再轉 v3。"""
        from studio import bookmeta, migrate, sections
        with tempfile.TemporaryDirectory(prefix="ns-rev-ja-") as ja_book:
            bookmeta.write(ja_book, lang="ja", title="ja_test")
            old_sc = "---\ntype: story-core\nstatus: draft\n---\n\n# 物語の核\n\n## 一行フック\n元のフック\n"
            new_sc = "---\ntype: story-core\nstatus: draft\n---\n\n# 物語の核\n\n## 一行フック\n反推フック\n"
            _write(ja_book, "bible/story-core.md", old_sc)
            _draft(ja_book, "bible/story-core.md", new_sc)
            r = reverse.adopt(ja_book, "bible", mode="merge", files=["bible/story-core.md"])
            self.assertEqual(r["merged"], 1)
            self.assertEqual(r["conflicts"], 1)
            merged_txt = _read(ja_book, "bible/story-core.md")
            self.assertNotIn("從正文反推（未併入，請核對）", merged_txt)
            self.assertEqual(sections.localize_doc(merged_txt, "ja"), merged_txt)
            self.assertFalse(migrate.needs_migration(ja_book))


if __name__ == "__main__":
    unittest.main()
