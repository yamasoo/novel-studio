# -*- coding: utf-8 -*-
"""測試角色參考圖搜尋（Wiki/AniList）、安全下載驗證與從圖反推視覺卡。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio import ref_image


class TestRefImage(unittest.TestCase):
    def test_split_tags_body_outfit(self):
        tags = [
            "1girl", "solo", "looking_at_viewer", "simple_background",
            "long_black_hair", "brown_eyes", "slender",
            "military_uniform", "white_gloves", "black_boots",
        ]
        body, outfit = ref_image.split_tags_body_outfit(tags)
        self.assertIn("long black hair", body)
        self.assertIn("brown eyes", body)
        self.assertNotIn("looking at viewer", body)
        self.assertNotIn("1girl", body)
        self.assertIn("military uniform", outfit)
        self.assertIn("white gloves", outfit)
        self.assertIn("black boots", outfit)

    def test_validate_public_url_blocks_local(self):
        with self.assertRaises(ref_image.RefImageError):
            ref_image._validate_public_url("http://127.0.0.1:8080/a.png")
        with self.assertRaises(ref_image.RefImageError):
            ref_image._validate_public_url("file:///etc/passwd")

    def test_suggest_wiki_url_from_kb(self):
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td) / "kb"
            kb.mkdir()
            (kb / "entry.md").write_text("---\nsource: https://example.fandom.com/wiki/Hero\n---\nbody\n", encoding="utf-8")
            self.assertEqual(ref_image.suggest_wiki_url(td), "https://example.fandom.com")

    def test_search_ref_images_dedupes_sources(self):
        wiki_res = [{"title": "Hero", "subtitle": "example.fandom.com", "source": "example.fandom.com",
                     "image_url": "https://img.example/1.png", "thumb_url": "https://img.example/1t.png", "page_url": ""}]
        ani_res = [
            {"title": "Hero", "subtitle": "AniList", "source": "AniList",
             "image_url": "https://img.example/1.png", "thumb_url": "https://img.example/1t.png", "page_url": ""},
            {"title": "Hero Alt", "subtitle": "AniList", "source": "AniList",
             "image_url": "https://img.example/2.jpg", "thumb_url": "https://img.example/2t.jpg", "page_url": ""},
        ]
        with mock.patch.object(ref_image, "_search_bangumi", return_value=[]), \
             mock.patch.object(ref_image, "_wiki_langlinks", return_value=[]), \
             mock.patch.object(ref_image, "_search_wiki_site", return_value=wiki_res), \
             mock.patch.object(ref_image, "_search_anilist", return_value=ani_res), \
             mock.patch.object(ref_image, "_search_jikan", return_value=[]):
            items = ref_image.search_ref_images("Hero", wiki_url="https://example.fandom.com")
        self.assertEqual([x["image_url"] for x in items], ["https://img.example/1.png", "https://img.example/2.jpg"])

    def test_chinese_query_bridges_to_en_for_anilist_and_wiki(self):
        bgm = [{"title": "英雄 (Hero)", "subtitle": "ヒーロー", "source": "Bangumi",
                "image_url": "https://bgm.tv/img/1.jpg", "thumb_url": "https://bgm.tv/img/1m.jpg",
                "page_url": "https://bgm.tv/character/1", "native_name": "ヒーロー"}]
        ani_calls = []
        wiki_calls = []
        with mock.patch.object(ref_image, "_search_bangumi", return_value=bgm), \
             mock.patch.object(ref_image, "_wiki_langlinks", return_value=["Hero Name"]), \
             mock.patch.object(ref_image, "_search_wiki_site", side_effect=lambda u, q, limit=6: wiki_calls.append(q) or []), \
             mock.patch.object(ref_image, "_search_anilist", side_effect=lambda q, limit=6: ani_calls.append(q) or []), \
             mock.patch.object(ref_image, "_search_jikan", return_value=[]):
            items, resolved = ref_image.search_ref_images("中文角色名", wiki_url="https://example.fandom.com", return_meta=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "Bangumi")
        self.assertIn("Hero Name", resolved)
        self.assertEqual(ani_calls, ["Hero Name"])
        self.assertEqual(wiki_calls, ["Hero Name"])

    def test_reverse_image_to_vcard_writes_structured_and_legacy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            book = Path(td) / "book"
            book.mkdir(parents=True)
            (root / "picwrite").mkdir(parents=True)
            (root / "picwrite" / "config.example.json").write_text("{}", encoding="utf-8")
            (book / "book.json").write_text(json.dumps({"schema_version": 3, "lang": "zh-TW", "title": "Test"}), encoding="utf-8")
            char_p = book / "bible" / "characters" / "測試角色.md"
            char_p.parent.mkdir(parents=True)
            char_p.write_text("# 測試角色\n\n角色簡介。\n", encoding="utf-8")
            img_p = book / "illust" / "characters" / "測試角色" / "ref.png"
            img_p.parent.mkdir(parents=True)
            img_p.write_bytes(b"\x89PNG\r\n\x1a\n")

            # 既有視覺卡（不同 id 如 hero_custom）存在時，應原地更新同一張卡而不另建重複檔
            from studio import visual_card
            visual_card.save_card(book, visual_card.normalize_card(
                {"id": "hero_custom", "name": "測試角色", "source": "bible/characters/測試角色.md"},
                name="測試角色", source="bible/characters/測試角色.md",
            ))

            fake_analysis = {
                "source": "wd14",
                "positive": "1girl, silver_hair, blue_eyes, dark_coat, white_shirt",
                "caption": "",
            }
            with mock.patch("picwrite.tagger.analyze_image", return_value=fake_analysis):
                out = ref_image.reverse_image_to_vcard(str(root), str(book), "bible/characters/測試角色.md", str(img_p))
            self.assertEqual(out["engine"], "wd14")
            self.assertEqual(out["vcard_file"], "bible/visual-cards/hero_custom.md")
            self.assertIn("silver hair", out["body_tags"])
            self.assertIn("dark coat", out["outfit_tags"])
            self.assertTrue((book / out["vcard_file"]).is_file())
            self.assertIn("silver hair", (book / out["vcard_file"]).read_text(encoding="utf-8"))
            self.assertIn("silver hair", char_p.read_text(encoding="utf-8"))

            # 也測 VLM 只回傳自然語言 caption（positive 為空）時，sections.head 也會寫入不為空
            fake_vlm = {
                "source": "vlm",
                "positive": "",
                "caption": "A young man with wavy brown hair and sharp brown eyes in a navy military uniform.",
                "prompt": "A young man with wavy brown hair and sharp brown eyes in a navy military uniform.",
            }
            with mock.patch("picwrite.tagger.analyze_image", return_value=fake_vlm):
                out2 = ref_image.reverse_image_to_vcard(str(root), str(book), "bible/characters/測試角色.md", str(img_p))
            self.assertEqual(out2["engine"], "vlm")
            vc_txt = (book / out2["vcard_file"]).read_text(encoding="utf-8")
            self.assertIn("wavy brown hair", vc_txt)


if __name__ == "__main__":
    unittest.main()
