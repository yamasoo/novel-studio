# -*- coding: utf-8 -*-
"""Block 2 文學工程進階五項：狀態卡拆段、必須修軟性確認、伏筆一鍵鈕、資訊揭露階梯、卷綱結構節點。"""
import importlib
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from studio import lang as lang_mod, layout, project, prompts, reverse, sections, tracking  # noqa: E402

TPL = os.path.join("skills", "novel-setup", "templates")
EDITIONS = {"zh-TW": "plugin", "en": "plugin-en", "ja": "plugin-ja"}
SNAP_KEYS = ("current_position", "main_progress", "present_characters",
             "next_chapter_promises", "continuity_risks", "active_foreshadowing")


def _tpl(lang, name):
    return project.read_text(os.path.join(ROOT, EDITIONS[lang], TPL, name))


def _block(text, heading):
    m = re.search(r"(?m)^## " + re.escape(heading) + r"[ \t]*$\n?(.*?)(?=^#{1,2}[ \t]|\Z)", text, re.S)
    return m.group(1).strip("\n") if m else None


def _state_data(long_constraints=None):
    sc = {k: [k + " 的值"] for k in SNAP_KEYS}
    if long_constraints is not None:
        sc["long_term_constraints"] = long_constraints
    return {"state_card": sc}


class StateCardWritebackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        prompts.set_lang("zh-TW")

    def tearDown(self):
        prompts.set_lang("zh-TW")
        self.tmp.cleanup()

    def _book(self, lang):
        book = os.path.join(self.tmp.name, "book-" + lang)
        shutil.copytree(os.path.join(ROOT, "demo", "退婚之後"), book)
        lang_mod.set_book_lang(book, lang)
        prompts.set_lang(lang)
        return book

    def _old_card(self, lang, facts_lines):
        lines = ["---", "type: state-card", "updated_through: 2", "---", "",
                 "# " + sections.title("state-card", lang)]
        for i, (k, _) in enumerate(tracking.STATE_KEYS, 1):
            lines += ["", "## %d. %s" % (i, sections.label("state-card", k, lang))]
            lines += facts_lines if k == "long_term_constraints" else ["- 舊的 " + k]
        return "\n".join(lines) + "\n"

    def test_old_format_is_migrated_and_snapshot_updated(self):
        book = self._book("zh-TW")
        p = layout.path(book, layout.STATE_CARD)
        facts = ["- 林晚不會武功", "- 第一卷玉珮只浮字"]
        project.write_atomic(p, self._old_card("zh-TW", facts))
        log = tracking.apply_writeback(book, 3, "試章", 100, _state_data(["AI 亂改的約束"]))
        self.assertIn("狀態卡", log)
        text = project.read_text(p)
        self.assertIn("## 不可變更事實", text)
        self.assertIn("## 本章快照", text)
        self.assertNotIn("## 1. 目前位置", text)
        self.assertEqual("\n".join(facts), _block(text, "不可變更事實"))
        self.assertNotIn("AI 亂改的約束", text)
        for k in SNAP_KEYS:
            self.assertEqual("- %s 的值" % k, sections.find(text, "state-card", k, level=3).strip())
        self.assertNotIn("舊的 current_position", text)
        fm, _ = project.split_frontmatter(text)
        self.assertEqual(3, tracking._chno(fm.get("updated_through")))

    def test_immutable_facts_preserved_verbatim(self):
        book = self._book("zh-TW")
        p = layout.path(book, layout.STATE_CARD)
        facts = "<!-- 作者維護 -->\n- 規則 A\n\n- 規則 B"
        old = ("---\ntype: state-card\nupdated_through: 2\n---\n\n# 狀態卡\n\n"
               "## 不可變更事實\n" + facts + "\n\n## 本章快照\n\n### 目前位置\n- 舊位置\n")
        project.write_atomic(p, old)
        tracking.apply_writeback(book, 3, "試章", 100, _state_data(["被忽略的約束"]))
        text = project.read_text(p)
        self.assertEqual(facts, _block(text, "不可變更事實"))
        self.assertNotIn("被忽略的約束", text)
        self.assertNotIn("- 舊位置", text)

    def test_three_languages_write_new_structure(self):
        facts_by = {
            "zh-TW": ["- 規則甲", "- 規則乙"],
            "en": ["- Rule A never changes", "- Rule B stays"],
            "ja": ["- ルールAは変えない", "- ルールBも変えない"],
        }
        for lang in ("zh-TW", "en", "ja"):
            with self.subTest(lang=lang):
                book = self._book(lang)
                p = layout.path(book, layout.STATE_CARD)
                project.write_atomic(p, self._old_card(lang, facts_by[lang]))
                tracking.apply_writeback(book, 3, "t", 100, _state_data(["AI change"]))
                text = project.read_text(p)
                facts_head, snap_head = tracking.STATE_FACTS_HEAD[lang], tracking.STATE_SNAPSHOT_HEAD[lang]
                self.assertIn("## " + facts_head, text)
                self.assertIn("## " + snap_head, text)
                self.assertEqual("\n".join(facts_by[lang]), _block(text, facts_head))
                for k in SNAP_KEYS:
                    self.assertIn("### " + sections.label("state-card", k, lang), text)
                self.assertNotIn("AI change", text)

    def test_missing_state_card_gets_default_facts(self):
        book = self._book("zh-TW")
        p = layout.path(book, layout.STATE_CARD)
        os.remove(p)
        tracking.apply_writeback(book, 3, "t", 100, _state_data())
        text = project.read_text(p)
        self.assertEqual("- （無）", _block(text, "不可變更事實"))
        self.assertIn("## 本章快照", text)

    def test_old_headings_remain_readable_and_localizable(self):
        old = "---\ntype: state-card\n---\n\n# 狀態卡\n\n## 5. 長期約束\n- 不吃香菜\n\n## 7. 活躍伏筆\n- F001\n"
        self.assertEqual("long_term_constraints", sections.id_of("state-card", "5. 長期約束"))
        self.assertEqual("active_foreshadowing", sections.id_of("state-card", "7. 活躍伏筆"))
        self.assertIn("不吃香菜", sections.find(old, "state-card", "long_term_constraints"))
        loc = sections.localize(old, "state-card", "en")
        self.assertIn("## 5. Long-term constraints", loc)
        self.assertIn("## 7. Active foreshadowing", loc)


class TemplatesTest(unittest.TestCase):
    def test_state_card_templates_have_two_parts_and_six_snapshot_fields(self):
        for lang in ("zh-TW", "en", "ja"):
            with self.subTest(lang=lang):
                text = _tpl(lang, "state-card.md")
                self.assertEqual(2, len(re.findall(r"(?m)^## ", text)))
                self.assertEqual(6, len(re.findall(r"(?m)^### ", text)))
                self.assertIn("## " + tracking.STATE_FACTS_HEAD[lang], text)
                self.assertIn("## " + tracking.STATE_SNAPSHOT_HEAD[lang], text)
                for k in SNAP_KEYS:
                    self.assertIn("### " + sections.label("state-card", k, lang), text)
                for old in ("## 5. 長期約束", "## 5. Long-term constraints", "## 5. 長期の制約"):
                    self.assertNotIn(old, text)

    def test_world_templates_use_information_reveal_ladder(self):
        want = {"zh-TW": "資訊揭露階梯", "en": "Information reveal ladder", "ja": "情報の開示階段"}
        for lang, head in want.items():
            with self.subTest(lang=lang):
                text = _tpl(lang, "world.md")
                self.assertEqual(1, len(re.findall(r"(?m)^## " + re.escape(head) + r"$", text)))
                for old in ("## 讀者何時知道", "## When the reader learns it", "## 読者が知る時期"):
                    self.assertNotIn(old, text)
                tiers = [x for x in (_block(text, head) or "").splitlines() if re.match(r"^- .+[：:]$", x)]
                self.assertEqual(4, len(tiers), tiers)

    def test_volume_outline_templates_have_structure_nodes(self):
        want = {
            "zh-TW": ("中點反轉章", "最低點", "高潮章"),
            "en": ("Midpoint reversal chapter", "Low point", "Climax chapter"),
            "ja": ("中点反転章", "最低点", "クライマックス章"),
        }
        for lang, labels in want.items():
            with self.subTest(lang=lang):
                text = _tpl(lang, "volume-outline.md")
                start = text.index("## " + sections.label("volume-outline", "contract", lang))
                end = text.index("## " + sections.label("volume-outline", "standing_rules", lang))
                pos = []
                for lab in labels:
                    m = re.search(r"(?m)^- " + re.escape(lab) + r"[：:]", text)
                    self.assertIsNotNone(m, lab)
                    pos.append(m.start())
                self.assertTrue(start < pos[0] < pos[1] < pos[2] < end, pos)


class PromptsAndReverseTest(unittest.TestCase):
    def tearDown(self):
        prompts.set_lang("zh-TW")

    def test_writeback_schema_uses_six_snapshot_fields(self):
        markers = {"zh_TW": "不可變更事實", "en": "immutable facts", "ja": "変更不可の事実"}
        for name, marker in markers.items():
            with self.subTest(pack=name):
                s = importlib.import_module("studio.prompts." + name).T["writeback_schema"]
                self.assertNotIn('"long_term_constraints"', s)
                for k in SNAP_KEYS:
                    self.assertIn('"%s"' % k, s)
                self.assertIn(marker, s)

    def test_volume_draft_prompt_lists_structure_fields(self):
        want = {"zh_TW": ("中點反轉章", "最低點", "高潮章"),
                "en": ("midpoint reversal chapter", "low point", "climax chapter"),
                "ja": ("中点反転章", "最低点", "クライマックス章")}
        for name, labels in want.items():
            with self.subTest(pack=name):
                s = importlib.import_module("studio.prompts." + name).T["task_volume_draft"]
                for lab in labels:
                    self.assertIn(lab, s)

    def test_reverse_render_outline_has_structure_fields_with_defaults(self):
        want = {"zh-TW": ("中點反轉章", "最低點", "高潮章"),
                "en": ("Midpoint reversal chapter", "Low point", "Climax chapter"),
                "ja": ("中点反転章", "最低点", "クライマックス章")}
        book = {"whole_book": {"main_line": "主線", "ending": "結局"}}
        vols = [{"volume_name": "第一卷", "start": 1, "end": 3, "volume_goal": "g",
                 "main_opponent": "o", "volume_climax": "c", "volume_new_hook": "h"}]
        for lang, labels in want.items():
            with self.subTest(lang=lang):
                prompts.set_lang(lang)
                _, files = reverse.render_outline(book, vols, [])
                text = files[0][1]
                unk = prompts.cur()["rev_unknown"]
                sep = ": " if lang == "en" else "："
                for lab in labels:
                    self.assertIn("- %s%s%s" % (lab, sep, unk), text)


class FrontendTest(unittest.TestCase):
    def test_accept_soft_confirm_when_must_fix(self):
        js = project.read_text(os.path.join(ROOT, "static", "page_chapter.js"))
        self.assertIn('x.severity === "必須修"', js)
        self.assertIn("這章審查還有 ${must} 條『必須修』意見。要先採用嗎？（之後仍可回來修訂）", js)
        self.assertLess(js.index("這章審查還有 ${must}"), js.index('"/accept?provider="'))

    def test_foreshadow_buttons_edit_existing_table_file(self):
        js = project.read_text(os.path.join(ROOT, "static", "page_tracking.js"))
        for s in ('"延後"', '"廢棄"', '"已結束"', "n ? n + 10 : latest + 1 + 20",
                  "LAYOUT.FORESHADOWING", 'method: "PUT"', '"/file?path="'):
            self.assertIn(s, js)
        self.assertIn('"planned_payoff"', js)
        self.assertIn('"status"', js)


if __name__ == "__main__":
    unittest.main()
