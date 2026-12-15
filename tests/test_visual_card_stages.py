# -*- coding: utf-8 -*-
"""跨卷角色外觀階段（stages）：追加不覆蓋、依章號解析、角色卡 ## 外觀同步追加測試。"""
import os
import tempfile
import unittest

from studio import illust, layout, project, visual_card


class VisualCardStagesTest(unittest.TestCase):
    def _make_book(self, root):
        for sub in (layout.CHARACTERS, layout.VISUAL_CARDS, layout.TRACKING):
            os.makedirs(layout.path(root, sub), exist_ok=True)
        char_rel = layout.CHARACTERS + "/甲.md"
        project.write_atomic(
            layout.path(root, char_rel),
            "---\ntype: character\nname: 甲\nrole: protagonist\nstatus: canon\n---\n\n"
            "## 外在\n- 基準：黑短髮、洗舊灰麻工裝。\n\n## 內在\n冷靜。\n",
        )
        base = visual_card.normalize_card({
            "id": "char_a",
            "name": "甲",
            "source": char_rel,
            "sections": {
                "head": ["a 20-year-old man", "short black hair", "dark eyes"],
                "body": ["lean build"],
                "accessory": ["brass pocket watch"],
            },
            "outfits": {
                "default": {"top": ["worn gray linen shirt"], "bottom": ["dark work pants"], "notes": "第一卷日常"},
            },
        })
        visual_card.save_card(root, base)
        return char_rel, base

    def test_upsert_stage_preserves_base_and_resolves_by_chapter(self):
        with tempfile.TemporaryDirectory() as d:
            char_rel, base = self._make_book(d)
            _, saved, _, synced = visual_card.upsert_stage(
                d, base,
                stage_data={
                    "id": "vol2", "label": "第二卷・上城時期", "from_chapter": 21,
                    "head_add": ["faint scar on left eyebrow"],
                    "accessory_add": ["silver monocle"],
                    "notes": "換穿深藍訂製大衣，左眉尾多了一道淺疤",
                },
                outfit_data={"top": ["navy tailored coat"], "bottom": ["black trousers"], "notes": "第二卷正裝"},
                sync_character=True,
            )
            self.assertTrue(synced)
            # Base appearance and default outfit untouched
            self.assertIn("short black hair", saved["sections"]["head"])
            self.assertIn("worn gray linen shirt", saved["outfits"]["default"]["top"])
            self.assertIn("vol2", saved["outfits"])

            # Chapter 10 -> base appearance
            p10 = illust._card_parts_from_vcard(saved, chapter_no=10)
            self.assertEqual(p10["stage_id"], "")
            self.assertIn("worn gray linen shirt", p10["outfit_tags"])
            self.assertNotIn("silver monocle", p10["body_tags"])

            # Chapter 21 -> vol2 appearance
            p21 = illust._card_parts_from_vcard(saved, chapter_no=21)
            self.assertEqual(p21["stage_id"], "vol2")
            self.assertIn("navy tailored coat", p21["outfit_tags"])
            self.assertIn("silver monocle", p21["body_tags"])
            self.assertIn("faint scar on left eyebrow", p21["body_tags"])

            # Flashback override at ch 25 -> base
            p25_base = illust._card_parts_from_vcard(saved, chapter_no=25, stage_id="base")
            self.assertEqual(p25_base["stage_id"], "")
            self.assertIn("worn gray linen shirt", p25_base["outfit_tags"])

            # Character card ## 外觀 appended without overwriting old line
            char_txt = project.read_text(layout.path(d, char_rel))
            self.assertIn("基準：黑短髮、洗舊灰麻工裝。", char_txt)
            self.assertIn("- （第21章起）換穿深藍訂製大衣，左眉尾多了一道淺疤", char_txt)
            self.assertIn("## 內在", char_txt)

            # Re-saving same note does not duplicate line
            self.assertFalse(visual_card.append_appearance_note(d, char_rel, 21, "換穿深藍訂製大衣，左眉尾多了一道淺疤"))

    def test_delete_stage_keeps_base_card(self):
        with tempfile.TemporaryDirectory() as d:
            _, base = self._make_book(d)
            _, saved, _, _ = visual_card.upsert_stage(
                d, base, {"id": "vol2", "label": "第二卷", "from_chapter": 21}, None, sync_character=False
            )
            self.assertEqual(len(saved["stages"]), 1)
            _, after, _ = visual_card.delete_stage(d, saved, "vol2")
            self.assertEqual(after["stages"], [])
            self.assertIn("worn gray linen shirt", after["outfits"]["default"]["top"])


if __name__ == "__main__":
    unittest.main()
