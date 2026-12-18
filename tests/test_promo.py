# -*- coding: utf-8 -*-
"""宣傳頁：素材整理、劇透預設不放、金句拆句、簡報轉義與離線、下載與播放。"""
import os
import re
import shutil
import tempfile
import unittest

from studio import export, layout, project, promo, webdav

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082")


def _copy(case, name):
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    d = os.path.join(tmp.name, name)
    shutil.copytree(os.path.join(HERE, "demo", name), d)
    return d


class PromoTest(unittest.TestCase):
    def setUp(self):
        self.d = _copy(self, "退婚之後")

    def _slides(self, **kw):
        return {s["id"]: s["text"] for s in promo.default_slides(self.d, **kw)}

    def test_spoilers_stay_out_by_default(self):
        s = self._slides()
        self.assertNotIn("ending", s)
        whole = "\n".join(s.values())
        for secret in ("決裂", "設計讓林父入獄", "當眾對帳", "帳在玉裡"):
            self.assertNotIn(secret, whole)
        full = self._slides(spoilers=True)
        self.assertIn("決裂", full["ending"])
        self.assertIn("設計讓林父入獄", full["conflict"])
        self.assertIn("當眾對帳", full["structure"])

    def test_cast_puts_the_protagonist_first_and_tidies_labels(self):
        s = self._slides()
        self.assertTrue(s["cast"].startswith("林晚："))
        self.assertIn("想要什麼：查清", s["protagonist"])
        self.assertNotIn("（外在目標）", s["protagonist"])

    def test_empty_book_still_has_a_cover_only(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual([x["id"] for x in promo.default_slides(d)], ["cover"])

    def test_template_hints_and_blank_fields_are_not_content(self):
        project.write_atomic(layout.path(self.d, layout.STORY_CORE),
                             "---\ntype: story-core\n---\n\n## 一句話鉤子\n<!-- 寫一句 -->\n\n## 題材與定位\n- 題材：\n- 目標讀者：大家\n")
        s = self._slides()
        self.assertEqual(s["cover"], "")
        self.assertEqual(s["genre"], "目標讀者：大家")

    def test_all_three_languages(self):
        for book, word in (("en_TheLanternRoad", "Characters"), ("ja_辺境の薬師と竜の約束", "主な登場人物")):
            d = _copy(self, book)
            slides = {s["id"]: s for s in promo.default_slides(d)}
            self.assertEqual(slides["cast"]["title"], word)
            self.assertGreaterEqual(len(slides), 10)
            self.assertTrue(promo.quotes(d, 1))

    def test_quotes_never_cut_inside_a_quotation(self):
        q = promo.quotes(self.d, 1)
        self.assertTrue(q)
        for s in q:
            self.assertEqual(s.count("「"), s.count("」"), s)
            self.assertTrue(promo.QUOTE_MIN <= len(s) <= promo.QUOTE_MAX)
        with self.assertRaises(promo.PromoError):
            promo.quotes(self.d, 99)
        with self.assertRaises(promo.PromoError):      # 第 3 章只有候選稿，還沒採用
            promo.quotes(self.d, 3)

    def test_deck_is_one_escaped_offline_file(self):
        r = promo.build_deck(self.d, {"title": "<b>書</b>", "theme": "ink", "slides": [
            {"id": "cover", "title": "", "text": "鉤子"},
            {"id": "genre", "title": "題材", "text": "題材：<script>alert(1)</script>"},
            {"id": "x", "title": "不要的", "text": "不該出現", "on": False}]})
        page = project.read_text(os.path.join(self.d, "export", r["file"]))
        self.assertEqual(r["slides"], 2)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<b>書", page)
        self.assertNotIn("不該出現", page)
        self.assertIsNone(re.search(r"""(?:src|href)=["'](?!data:)|url\(|@import|https?://""", page))
        self.assertIn(r["file"], [x["file"] for x in export.list_exports(self.d)])
        self.assertTrue(export.export_path(self.d, r["file"]))
        saved = promo.source(self.d)["saved"]
        self.assertEqual(len(saved["slides"]), 3)
        self.assertIs(saved["slides"][2]["on"], False)

    def test_deck_embeds_main_images(self):
        for rel in ("illust/cover", "illust/characters/林晚"):
            d = os.path.join(self.d, *rel.split("/"))
            os.makedirs(d)
            with open(os.path.join(d, "a.png"), "wb") as f:
                f.write(PNG)
            project.write_atomic(os.path.join(d, layout.ILLUST_INDEX), '{"main": "a.png"}')
        src = promo.source(self.d)
        self.assertEqual([x["target"] for x in src["images"]], ["cover", "entity:bible/characters/林晚.md"])
        on = promo.build_deck(self.d, {"slides": src["slides"]})
        off = promo.build_deck(self.d, {"slides": src["slides"], "images": False})
        count = lambda r: project.read_text(os.path.join(self.d, "export", r["file"])).count("data:image")
        self.assertEqual((count(on), count(off)), (2, 0))

    def test_bad_input(self):
        for opts in ({}, {"slides": "x"}, {"slides": [{"id": "genre", "text": ""}]}, None):
            with self.assertRaises(promo.PromoError):
                promo.build_deck(self.d, opts)
        ok = promo.build_deck(self.d, {"theme": "../x", "slides": [{"id": "../../a", "title": "t", "text": "t"}]})
        self.assertNotIn("..", ok["file"])

    def test_deck_is_never_pushed_over_the_novel(self):
        with self.assertRaises(webdav.WebDAVError):
            webdav.push_export(self.d, {}, self.d, {"file": "a_pitch.html"})


if __name__ == "__main__":
    unittest.main()
