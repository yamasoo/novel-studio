# -*- coding: utf-8 -*-
"""picwrite 整合進 novel-studio 的路由、llama_hub 委派與候選稿隔離測試。"""
import tempfile
import unittest
from pathlib import Path

from picwrite import llama_mgr as pw_llama
from picwrite import meta_parser, workspace


class TestPicwriteIntegration(unittest.TestCase):
    def test_routes_mounted_without_multipart(self):
        import app as ns_app

        paths = set(ns_app.app.openapi()["paths"].keys())
        self.assertIn("/api/picwrite/health", paths)
        self.assertIn("/api/picwrite/projects", paths)
        self.assertIn("/api/picwrite/projects/{pid}/images", paths)
        self.assertIn("/api/picwrite/projects/{pid}/analyze", paths)
        self.assertIn("/api/picwrite/projects/{pid}/generate", paths)
        self.assertIn("/api/picwrite/projects/{pid}/send-to-ns/{ns_book_id}", paths)
        self.assertIn("/api/picwrite/projects/{pid}/import-ns-chars/{ns_book_id}", paths)

    def test_llama_mgr_delegates_to_studio_hub(self):
        hub = pw_llama._get_hub()
        self.assertIsNotNone(hub)
        self.assertEqual(hub.__name__, "studio.llama_hub")

    def test_send_to_ns_candidates_never_touches_manuscript(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ns_book = Path(td) / "book"
            (ns_book / "manuscript").mkdir(parents=True)
            ms = ns_book / "manuscript" / "ch-0001.md"
            ms.write_text("# 第一章\n\n正式正文\n", encoding="utf-8")

            proj = workspace.create_project(ws, title="番外")
            # 附上一個最小合法 PNG，驗證送入候選稿時同步匯入該章節插圖
            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            workspace.add_image(ws, proj["id"], "scene_01.png", png_bytes)
            workspace.update_project(ws, proj["id"], {"story_draft": "# 番外\n\n看圖寫作草稿"})
            res = workspace.send_draft_to_ns_candidates(ws, proj["id"], ns_book)
            self.assertEqual(res["filename"], "ch-0002.md")
            self.assertEqual(res["illustrations_added"], 1)
            self.assertTrue((ns_book / "candidates" / "ch-0002.md").is_file())
            ch_illust_dir = ns_book / "illust" / "chapters" / "ch-0002"
            self.assertTrue((ch_illust_dir / "_illustrations.json").is_file())
            self.assertTrue((ch_illust_dir / res["illustration_files"][0]).is_file())
            self.assertEqual(ms.read_text(encoding="utf-8"), "# 第一章\n\n正式正文\n")

    def test_meta_parser_clean_prompt(self):
        cleaned = meta_parser.clean_prompt_for_story("masterpiece, score_9, 1girl, (silver hair:1.2), moonlight, <lora:test:0.8>")
        self.assertIn("silver hair", cleaned)
        self.assertNotIn("masterpiece", cleaned)
        self.assertNotIn("<lora:", cleaned)

    def test_tail_loop_and_paraphrase_dedup(self):
        from picwrite import story_gen

        txt = (
            "# 標題\n\n"
            "第一段正常的開場情節，兩人在石室中對望。\n\n"
            "鐵鏈輕輕晃動，她的呼吸在冰冷的空氣中化作白霧，唇角微微顫抖著靠向他的肩頭。\n\n"
            "他低聲喚著她的名字，指尖撫過她微涼的臉頰，讓沉默在黑暗中漸漸融化。\n\n"
            "鐵鏈再次輕輕晃動，她的呼吸在冰冷空氣中化作白霧，唇角微微顫抖地靠向他的肩頭。\n\n"
            "他低聲喚著她的名字，指尖輕撫她微涼的臉頰，沉默在黑暗中漸漸融化。"
        )
        out = story_gen._dedup_tail_paragraphs(txt)
        self.assertEqual(out.count("鐵鏈"), 1)
        self.assertEqual(out.count("低聲喚著"), 1)

    def test_comfyui_linked_string_and_negative_exclusion(self):
        import json

        graph = {
            "10": {"class_type": "StringConcatenate", "inputs": {"string_a": "1girl, silver hair", "string_b": "moonlit dungeon, kissing", "delimiter": ", "}},
            "11": {"class_type": "CLIPTextEncode", "inputs": {"text": ["10", 0]}},
            "12": {"class_type": "CLIPTextEncode", "inputs": {"text": "worst quality, lowres, bad anatomy"}},
            "13": {"class_type": "KSampler", "inputs": {"positive": ["11", 0], "negative": ["12", 0]}},
        }
        res = meta_parser._parse_comfyui_prompt(json.dumps(graph))
        self.assertIsNotNone(res)
        self.assertIn("silver hair", res["positive"])
        self.assertIn("moonlit dungeon", res["positive"])
        self.assertNotIn("worst quality", res["positive"])
        self.assertIn("worst quality", res["negative"])

    def test_sidecar_txt_webui_and_comfyui_pairing(self):
        webui_txt = (
            "masterpiece, 1girl, moonlight, bunny pose\n"
            "Negative prompt: worst quality, lowres\n"
            "Steps: 8, Model: TestModel"
        )
        p1 = meta_parser.parse_sidecar_text(webui_txt)
        self.assertEqual(p1["generator"], "sidecar_txt")
        self.assertIn("bunny pose", p1["cleaned"])
        self.assertIn("worst quality", p1["negative"])

        comfy_txt = (
            "newest, score_7_up, masterpiece, 1girl, grey hair, doorway, rating:explicit\n\n"
            "A girl with grey hair stands by an open doorway under soft light."
        )
        p2 = meta_parser.parse_sidecar_text(comfy_txt)
        self.assertEqual(p2["rating"], "explicit")
        self.assertIn("stands by an open doorway", p2["cleaned"])
        self.assertNotIn("score_7_up", p2["cleaned"])

        # 驗證 .txt 比圖片先抵達時也能自動配對套用
        with tempfile.TemporaryDirectory() as td:
            proj = workspace.create_project(td, title="測試")
            pid = proj["id"]
            workspace.attach_sidecar_text(td, pid, "scene_01.txt", p2)
            workspace.add_image(td, pid, "scene_01.png", b"\x89PNG\r\n\x1a\n")
            pending = workspace.pop_pending_sidecar(td, pid, "scene_01.png")
            self.assertIsNotNone(pending)
            res = workspace.attach_sidecar_text(td, pid, "scene_01.png", pending)
            self.assertTrue(res["matched"])
            self.assertEqual(res["image"]["analysis"]["source"], "sidecar_txt")
            self.assertEqual(res["image"]["analysis"]["rating"], "explicit")


if __name__ == "__main__":
    unittest.main()
