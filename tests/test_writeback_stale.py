# -*- coding: utf-8 -*-
"""章節末回寫自動登記（名詞表新列／新角色檔）不應把章綱判成「上游已變更」。"""
import os
import tempfile
import unittest

from studio import layout, project, tracking, upstream


def _w(d, rel, text):
    p = layout.path(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _card(no):
    return ("---\ntype: chapter-card\nchapter: %d\ntitle: 章%d\nstatus: approved\n---\n\n# 第%d章 章%d\n\n## 情節點\n1. 甲\n"
            % (no, no, no, no))


def _book(d):
    _w(d, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 舊\n")
    _w(d, layout.BOOK_OUTLINE, "---\ntype: book-outline\n---\n\n# 全書大綱\n\n## 總覽\n\n- 主線\n")
    _w(d, layout.OUTLINE_VOLUME_ONE, "---\ntype: volume-outline\nchapter_range: [1, 10]\nstatus: approved\n---\n\n# 卷綱\n\n## 卷契約\n\n- 目標\n")
    _w(d, layout.CHARACTERS + "/林晚.md", "---\ntype: character\nname: 林晚\nstatus: canon\n---\n\n# 林晚\n\n## 一句話\n\n- 主角\n")
    _w(d, layout.GLOSSARY, "---\ntype: glossary\n---\n\n# 名詞表\n\n| 名詞 | 類別 | 說明 | 注意 |\n|---|---|---|---|\n| 玉珮 | 物品 | 舊 | |\n")
    _w(d, layout.CHAPTER_CARDS + "/ch-0001.md", _card(1))
    _w(d, layout.CHAPTER_CARDS + "/ch-0002.md", _card(2))


DATA = {
    "summary": {"what_happened": "甲做了事", "situation_change": "局面變了", "new_elements": "新角色甲", "ends_on": "鉤子"},
    "state_card": {"current_position": ["卷一／第1章"], "main_progress": ["往前"],
                   "present_characters": ["林晚：還好"], "next_chapter_promises": ["下一件事"],
                   "continuity_risks": ["傷還沒好"], "active_foreshadowing": ["F001 玉珮"],
                   "long_term_constraints": ["這條不該被 AI 覆寫"]},
    "new_entities": [{"name": "新角色甲", "type": "角色", "explanation": "剛出場的配角"},
                     {"name": "新名詞乙", "type": "物品", "explanation": "一個新東西"}],
    "characters": [{"name": "林晚", "identity": "主角"}],
}


class WritebackStaleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = self.tmp.name
        _book(self.book)

    def test_writeback_registration_does_not_make_clean_cards_stale(self):
        c1 = layout.CHAPTER_CARDS + "/ch-0001.md"
        c2 = layout.CHAPTER_CARDS + "/ch-0002.md"
        upstream.stamp(self.book, c1)
        upstream.stamp(self.book, c2)
        self.assertFalse(upstream.check(self.book, c1)["stale"])
        before_hash = upstream.check(self.book, c1)["recorded"]
        tracking.apply_writeback(self.book, 1, "第一章", 1000, DATA)
        # 回寫真的自動登記了名詞表新列與新角色檔（上游來源內容確實變了）
        g = project.read_text(layout.path(self.book, layout.GLOSSARY))
        self.assertIn("新名詞乙", g)
        self.assertTrue(os.path.isfile(layout.path(self.book, layout.CHARACTERS + "/新角色甲.md")))
        # 但回寫前乾淨的章綱不該因此變成「上游已變更」：基準已重記
        for rel in (c1, c2):
            chk = upstream.check(self.book, rel)
            self.assertFalse(chk["stale"], rel)
            self.assertNotEqual(chk["recorded"], before_hash if rel == c1 else "")
        fm = project.split_frontmatter(project.read_text(layout.path(self.book, c1)))[0]
        self.assertEqual("written", fm.get("status"))

    def test_already_stale_card_stays_stale_after_writeback(self):
        c1 = layout.CHAPTER_CARDS + "/ch-0001.md"
        c2 = layout.CHAPTER_CARDS + "/ch-0002.md"
        upstream.stamp(self.book, c1)
        upstream.stamp(self.book, c2)
        _w(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 作者真的改了\n")
        self.assertTrue(upstream.check(self.book, c1)["stale"])
        tracking.apply_writeback(self.book, 1, "第一章", 1000, DATA)
        self.assertTrue(upstream.check(self.book, c1)["stale"])     # 不掩蓋真的上游變更
        self.assertTrue(upstream.check(self.book, c2)["stale"])

    def test_legacy_card_without_hash_is_left_untouched(self):
        c2 = layout.CHAPTER_CARDS + "/ch-0002.md"
        tracking.apply_writeback(self.book, 1, "第一章", 1000, DATA)
        chk = upstream.check(self.book, c2)
        self.assertEqual("", chk["recorded"])                      # 本來沒基準的舊章綱不會被硬蓋
        self.assertFalse(chk["stale"])

    def test_claude_code_settle_rebases_clean_cards_after_registration(self):
        from studio import runner
        c1 = layout.CHAPTER_CARDS + "/ch-0001.md"
        c2 = layout.CHAPTER_CARDS + "/ch-0002.md"
        upstream.stamp(self.book, c1)
        upstream.stamp(self.book, c2)
        before = runner._doc_snapshot(self.book)
        clean = runner._clean_cards_before(self.book)
        self.assertEqual(sorted(clean), sorted([c1, c2]))
        # 模擬 Claude Code 直接寫檔：回寫登錄新名詞、新角色，並把第 1 章章綱改成 written
        _w(self.book, layout.GLOSSARY,
           project.read_text(layout.path(self.book, layout.GLOSSARY)) + "| 新名詞乙 | 物品 | 新東西 | |\n")
        _w(self.book, layout.CHARACTERS + "/新角色甲.md",
           "---\ntype: character\nname: 新角色甲\nrole: supporting\nstatus: canon\n---\n\n# 新角色甲\n")
        _w(self.book, c1, _card(1).replace("status: approved", "status: written"))
        runner._settle_ai_writes(self.book, before)
        runner._rebase_clean_cards(self.book, clean)
        fm = project.split_frontmatter(project.read_text(layout.path(self.book, c1)))[0]
        self.assertEqual("draft", fm.get("status"))               # AI 改過的章綱回到 draft（要作者核可）
        for rel in (c1, c2):
            self.assertFalse(upstream.check(self.book, rel)["stale"], rel)

    def test_claude_code_settle_keeps_previously_stale_card_stale(self):
        from studio import runner
        c1 = layout.CHAPTER_CARDS + "/ch-0001.md"
        c2 = layout.CHAPTER_CARDS + "/ch-0002.md"
        upstream.stamp(self.book, c1)
        upstream.stamp(self.book, c2)
        _w(self.book, layout.STORY_CORE, "---\ntype: story-core\n---\n\n# 故事核心\n\n## 一句話\n\n- 作者真的改了\n")
        before = runner._doc_snapshot(self.book)
        clean = runner._clean_cards_before(self.book)
        self.assertEqual(clean, [])
        _w(self.book, layout.GLOSSARY,
           project.read_text(layout.path(self.book, layout.GLOSSARY)) + "| 新名詞乙 | 物品 | 新東西 | |\n")
        runner._settle_ai_writes(self.book, before)
        runner._rebase_clean_cards(self.book, clean)
        self.assertTrue(upstream.check(self.book, c1)["stale"])
        self.assertTrue(upstream.check(self.book, c2)["stale"])


if __name__ == "__main__":
    unittest.main()
