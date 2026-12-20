# -*- coding: utf-8 -*-
"""場景沙盒單元與整合測試。"""
import json
import os
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from sandbox import bridge, generator, prompts, publish, simulator, templates, workspace
from sandbox.router import build_router


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _make_sample_book(self, book_id="demo-book"):
        bdir = os.path.join(self.lib, book_id)
        for sub in ("bible/characters", "bible/factions", "bible/world", "tracking", "manuscript", "outline/drafts", "candidates"):
            os.makedirs(os.path.join(bdir, *sub.split("/")), exist_ok=True)
        with open(os.path.join(bdir, "book.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "示範小說", "schema_version": 3}, f, ensure_ascii=False)
        with open(os.path.join(bdir, "bible/characters/yang.md"), "w", encoding="utf-8") as f:
            f.write("---\ntype: character\nname: 楊威利\nrole: protagonist\n---\n\n歷史學家出身的提督。\n")
        with open(os.path.join(bdir, "bible/factions/alliance.md"), "w", encoding="utf-8") as f:
            f.write("---\ntype: faction\nname: 自由行星同盟\n---\n\n民主共和國。\n")
        with open(os.path.join(bdir, "bible/world/iserlohn.md"), "w", encoding="utf-8") as f:
            f.write("---\ntype: world\nname: 伊澤爾隆要塞\ntags: [要塞, 補給樞紐]\n---\n\n液態金屬裝甲。\n")
        with open(os.path.join(bdir, "tracking/relations.md"), "w", encoding="utf-8") as f:
            f.write("| 誰 | 對誰 | 態度 | 備註 |\n|---|---|---|---|\n| 楊威利 | 萊因哈特 | 敬佩 | 宿敵 |\n")
        with open(os.path.join(bdir, "tracking/timeline.md"), "w", encoding="utf-8") as f:
            f.write("| 故事時間 | 事件 | 相關角色 | 備註 |\n|---|---|---|---|\n| 宇宙曆796年 | 亞斯提會戰 | 楊威利 | 開端 |\n")
        # 驗證紅線：manuscript 內容在整個測試期間不得被改動
        self.ms_path = os.path.join(bdir, "manuscript/ch01.md")
        with open(self.ms_path, "w", encoding="utf-8") as f:
            f.write("ORIGINAL MANUSCRIPT")
        return bdir

    def test_world_crud_snapshot_and_fork(self):
        meta = workspace.create_world(self.lib, "銀河邊境", genres=["military", "scifi"])
        wid = meta["id"]
        self.assertEqual(meta["genres"], ["military", "scifi"])

        workspace.save_character(self.lib, wid, {
            "id": "yang", "name": "楊威利", "faction_id": "alliance",
            "agenda": "保存艦隊與提早退役", "bottom_line": "不向獨裁屈服", "voice_anchor": "淡然自嘲",
        })
        workspace.save_faction(self.lib, wid, {"id": "alliance", "name": "自由行星同盟"})
        workspace.save_graph(self.lib, wid, {
            "nodes": [{"id": "loc-1", "name": "伊澤爾隆", "pos": {"x": 100, "y": 100}, "traits": ["要塞"]}],
            "routes": [],
        })
        workspace.save_tracking(self.lib, wid, "clocks", {"items": [{"id": "CLK01", "title": "政變倒數", "progress": 1, "max": 4}]})

        w = workspace.load_world(self.lib, wid)
        self.assertEqual(len(w["characters"]), 1)
        self.assertEqual(w["clocks"]["items"][0]["progress"], 1)

        snap = workspace.create_snapshot(self.lib, wid, label="開戰前")
        self.assertTrue(snap["id"].startswith("snap-"))

        run = workspace.create_run(self.lib, wid, {"title": "軍議", "location_id": "loc-1", "participants": ["yang"]})
        run = simulator.run_turn(
            self.lib, wid, run["id"], "請報告補給狀況",
            providers_list=[],
            llm_caller=lambda msgs, cfg: "楊威利啜了一口紅茶。\n\n1. 先撤回補給艦隊\n2. 改走迂迴航道\n3. 立刻強行突破",
        )
        self.assertEqual(len(run["turns"]), 2)

        forked = workspace.fork_run(self.lib, wid, run["id"], 0, new_title="另一種走向")
        self.assertEqual(forked["parent_id"], run["id"])
        self.assertEqual(len(forked["turns"]), 1)

    def test_prompt_knowledge_isolation_and_mixed_genres(self):
        meta = workspace.create_world(self.lib, "星海聖域", genres=["military", "scifi", "fantasy"])
        wid = meta["id"]
        workspace.save_character(self.lib, wid, {"id": "a", "name": "甲"})
        workspace.save_character(self.lib, wid, {"id": "b", "name": "乙"})
        workspace.save_tracking(self.lib, wid, "knowledge", {
            "items": [
                {"fact": "甲的秘密計畫", "known_by": ["a"]},
                {"fact": "遠方帝國的絕密", "known_by": ["c"]},
            ]
        })
        w = workspace.load_world(self.lib, wid)
        run_b = {"location_id": "", "participants": ["b"], "scene_brief": "密談", "prompt_config": {"custom_system": "語氣冷冽"}}
        prompt_b = prompts.build_system_prompt(w, run_b)

        self.assertIn("歷史／軍事／權謀硬約束", prompt_b)
        self.assertIn("科幻／太空歌劇硬約束", prompt_b)
        self.assertIn("奇幻／異世界／西幻硬約束", prompt_b)
        self.assertIn("語氣冷冽", prompt_b)
        self.assertNotIn("甲的秘密計畫", prompt_b)
        self.assertNotIn("遠方帝國的絕密", prompt_b)

    def test_bridge_import_and_safe_export(self):
        bdir = self._make_sample_book("book-a")
        meta = workspace.create_world(self.lib, "橋接測試", genres=["military"])
        wid = meta["id"]
        summary = bridge.import_from_book(self.lib, wid, bdir, "book-a")
        self.assertEqual(summary["characters"], 1)
        self.assertEqual(summary["factions"], 1)
        self.assertEqual(summary["nodes"], 1)
        self.assertEqual(summary["relations"], 1)
        self.assertEqual(summary["timeline"], 1)

        run = workspace.create_run(self.lib, wid, {"title": "測試場次", "participants": ["yang"]})
        res = bridge.export_run_to_book(self.lib, wid, run["id"], bdir, target_zone="drafts")
        self.assertTrue(res["rel_path"].startswith("outline/drafts/sandbox-"))
        self.assertTrue(os.path.isfile(os.path.join(bdir, *res["rel_path"].split("/"))))

        with self.assertRaises(workspace.SandboxError):
            bridge.export_run_to_book(self.lib, wid, run["id"], bdir, target_zone="manuscript")

        with open(self.ms_path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "ORIGINAL MANUSCRIPT")

    def test_router_endpoints(self):
        app = FastAPI()
        app.include_router(build_router(
            self.lib,
            lambda: self.lib,
            lambda bid: os.path.join(self.lib, bid),
            get_shared_providers=lambda: [],
        ))
        client = TestClient(app)

        r = client.get("/api/sandbox/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])

        r2 = client.post("/api/sandbox/worlds", json={"title": "API測試世界", "genres": ["scifi", "fantasy"]})
        self.assertEqual(r2.status_code, 200)
        wid = r2.json()["world"]["id"]

        r3 = client.get("/api/sandbox/worlds")
        self.assertEqual(len(r3.json()["worlds"]), 1)

        r4 = client.get("/api/sandbox/worlds/" + wid)
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(r4.json()["meta"]["genres"], ["scifi", "fantasy"])

        r5 = client.get("/api/sandbox/templates")
        self.assertEqual(r5.status_code, 200)
        self.assertGreaterEqual(len(r5.json()["templates"]), 9)

    def test_templates_crud(self):
        items = templates.list_templates(self.lib)
        ids = {t["id"] for t in items}
        self.assertIn("military_council", ids)
        self.assertIn("space_fleet_battle", ids)
        self.assertIn("dungeon_combat", ids)
        self.assertIn("tavern_talk", ids)
        self.assertIn("interactive_producer", ids)

        saved = templates.save_template(self.lib, "custom_heist", "---\nname: 潛入行動\ncategory: 自訂\n---\n\n低調潛入。\n")
        self.assertEqual(saved["name"], "潛入行動")
        loaded = templates.get_template(self.lib, "custom_heist")
        self.assertIn("低調潛入", loaded["body"])
        templates.delete_template(self.lib, "custom_heist")

    def test_ai_generators(self):
        meta = workspace.create_world(self.lib, "AI生成測試", genres=["military", "scifi"])
        wid = meta["id"]
        mock_world = json.dumps({
            "rules": "- 躍遷需冷卻 12 小時",
            "factions": [{"id": "empire", "name": "銀河帝國", "resources": "艦隊", "body": "中央集權"}],
            "nodes": [
                {"id": "odin", "name": "奧丁", "owner_faction": "empire", "traits": ["首都"]},
                {"id": "iserlohn", "name": "伊澤爾隆", "owner_faction": "empire", "traits": ["要塞"]},
            ],
            "routes": [{"from": "odin", "to": "iserlohn", "travel_time": "7日", "is_supply_line": True}],
            "clocks": [{"id": "CLK01", "title": "補給危機", "progress": 0, "max": 4, "trigger": "缺糧"}],
        }, ensure_ascii=False)
        res_w = generator.generate_world_graph(self.lib, wid, "兩大星域對峙", apply_changes=True, llm_caller=lambda m, c: mock_world)
        self.assertEqual(res_w["nodes"], 2)
        self.assertEqual(res_w["routes"], 1)
        self.assertEqual(res_w["factions"], 1)
        self.assertEqual(res_w["clocks"], 1)

        mock_chars = json.dumps({
            "characters": [{"id": "reinhard", "name": "萊因哈特", "faction_id": "empire", "location_id": "odin", "agenda": "奪權", "bottom_line": "姊姊安危", "voice_anchor": "銳利果斷"}],
            "relations": [{"who": "reinhard", "toward": "kircheis", "attitude": "絕對信任", "note": "摯友"}],
            "secrets": [{"fact": "帝國內部暗謀", "known_by": ["reinhard"]}],
        }, ensure_ascii=False)
        res_c = generator.generate_characters_and_secrets(self.lib, wid, "帝國雙璧", apply_changes=True, llm_caller=lambda m, c: mock_chars)
        self.assertEqual(res_c["characters"], 1)
        self.assertEqual(res_c["relations"], 1)
        self.assertEqual(res_c["secrets"], 1)

    def test_list_and_read_book_chapter(self):
        bdir = os.path.join(self.lib, "demo-book")
        ms = os.path.join(bdir, "manuscript")
        dr = os.path.join(bdir, "outline", "drafts")
        os.makedirs(ms, exist_ok=True)
        os.makedirs(dr, exist_ok=True)
        with open(os.path.join(ms, "ch-01.md"), "w", encoding="utf-8") as f:
            f.write("---\ntitle: 第一章 風暴前夜\n---\n\n" + "風雨欲來。" * 20)
        with open(os.path.join(dr, "alt.md"), "w", encoding="utf-8") as f:
            f.write("# 備用草稿\n\n另一種展開。")

        chapters = bridge.list_book_chapters(bdir, "demo-book")
        self.assertEqual(len(chapters), 2)
        zones = {c["zone"] for c in chapters}
        self.assertEqual(zones, {"manuscript", "drafts"})

        full = bridge.read_book_chapter(bdir, "demo-book", "manuscript", "ch-01.md")
        self.assertEqual(full["title"], "第一章 風暴前夜")
        self.assertFalse(full["truncated"])

        tailed = bridge.read_book_chapter(bdir, "demo-book", "manuscript", "ch-01.md", tail_chars=20)
        self.assertTrue(tailed["truncated"])
        self.assertIn("前略", tailed["text"])

        with self.assertRaises(workspace.SandboxError):
            bridge.read_book_chapter(bdir, "demo-book", "manuscript", "../book.json")

        # 驗證續寫 / 改寫模板與 Prompt 分流、latest 匯出與 origin_chapter 溯源
        ids = {t["id"] for t in templates.list_templates(self.lib)}
        self.assertIn("chapter_continue", ids)
        self.assertIn("chapter_rewrite", ids)

        wmeta = workspace.create_world(self.lib, "單章回寫測試", genres=["military"])
        wid = wmeta["id"]
        w = workspace.load_world(self.lib, wid)
        run = workspace.create_run(self.lib, wid, {
            "title": "改寫｜第一章 風暴前夜",
            "source_chapter": {"book_id": "demo-book", "zone": "manuscript", "rel_file": "ch-01.md", "title": "第一章 風暴前夜", "mode": "rewrite"},
            "turns": [
                {"role": "user", "speaker": "原章節參考（唯讀）", "content": "舊稿內容"},
                {"role": "assistant", "speaker": "沙盒推演", "content": "這是改寫完成的定稿正文。"},
            ],
        })
        sys_p = prompts.build_system_prompt(w, run, {"option_mode": "none"}, library_dir=self.lib)
        self.assertIn("單章改寫／修稿模式", sys_p)

        exp = bridge.export_run_to_book(self.lib, wid, run["id"], bdir, target_zone="candidates", export_mode="latest")
        self.assertEqual(exp["export_mode"], "latest")
        out_path = os.path.join(bdir, exp["rel_path"])
        with open(out_path, encoding="utf-8") as f:
            exported = f.read()
        self.assertIn("origin_chapter: manuscript/ch-01.md", exported)
        self.assertIn("這是改寫完成的定稿正文。", exported)
        self.assertNotIn("舊稿內容", exported)

    def test_phase2_roundtrip_and_phase3_publish(self):
        bdir = self._make_sample_book("rt-book")
        orig_ch = os.path.join(bdir, "manuscript", "ch-01.md")
        with open(orig_ch, "w", encoding="utf-8") as f:
            f.write("---\ntitle: 原章標題\n---\n\n原始第一段。\n")

        # Phase 2: ensure_world_for_book 重複呼叫應回傳同一個世界
        w1 = bridge.ensure_world_for_book(self.lib, bdir, "rt-book", book_title="測試書")
        w2 = bridge.ensure_world_for_book(self.lib, bdir, "rt-book", book_title="測試書")
        self.assertEqual(w1["id"], w2["id"])

        run = workspace.create_run(self.lib, w1["id"], {
            "title": "改寫｜原章標題",
            "source_chapter": {"book_id": "rt-book", "zone": "manuscript", "rel_file": "ch-01.md", "title": "原章標題", "mode": "rewrite"},
            "turns": [{"role": "assistant", "speaker": "沙盒推演", "content": "修訂後的第一段。\n\n新增第二段。"}],
        })
        exp = bridge.export_run_to_book(self.lib, w1["id"], run["id"], bdir, target_zone="candidates", export_mode="latest")
        cands = bridge.list_sandbox_candidates(bdir, "rt-book")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["origin_chapter"], "manuscript/ch-01.md")

        diff = bridge.diff_chapter_with_candidate(bdir, "manuscript", "ch-01.md", "candidates", exp["filename"])
        self.assertTrue(diff["changed"])
        self.assertIn("修訂後的第一段。", diff["diff"])

        applied = bridge.apply_candidate_to_chapter(bdir, "manuscript", "ch-01.md", "candidates", exp["filename"])
        self.assertTrue(os.path.isfile(os.path.join(bdir, applied["backup_path"])))
        with open(orig_ch, encoding="utf-8") as f:
            new_text = f.read()
        self.assertIn("title: 原章標題", new_text)
        self.assertIn("修訂後的第一段。", new_text)

        # Phase 3: Pixiv meta 生成（含 picwrite.meta_parser 清理）與 EPUB 3 匯出
        mock_meta = json.dumps({
            "title": "邊境風暴",
            "caption": "一段緊張的軍議與前線衝突。",
            "jp_tags": ["SF", "軍事", "オリジナル"],
            "cover_danbooru_tags": ["masterpiece", "1girl", "military_uniform", "spaceship", "dramatic_lighting", "best quality"],
        }, ensure_ascii=False)
        meta = publish.generate_pixiv_meta(self.lib, w1["id"], run["id"], llm_caller=lambda m, c: mock_meta)
        self.assertEqual(meta["title"], "邊境風暴")
        self.assertIn("軍事", meta["jp_tags"])
        # masterpiece / best quality 應被 picwrite.meta_parser 淨化移除
        self.assertNotIn("masterpiece", meta["cover_danbooru_tags"])
        self.assertIn("military uniform", meta["cover_danbooru_tags"])

        fname, epub_bytes = publish.export_run_epub(self.lib, w1["id"], run["id"])
        self.assertTrue(fname.endswith(".epub"))
        self.assertTrue(epub_bytes.startswith(b"PK"))

    def test_append_and_delete(self):
        bdir = self._make_sample_book("app-del-book")
        orig_ch = os.path.join(bdir, "manuscript", "ch-01.md")
        with open(orig_ch, "w", encoding="utf-8") as f:
            f.write("---\ntitle: 第一章\n---\n\n原本的內容。\n")

        w = bridge.ensure_world_for_book(self.lib, bdir, "app-del-book", book_title="測試書")
        run = workspace.create_run(self.lib, w["id"], {
            "title": "續寫｜第一章",
            "source_chapter": {"book_id": "app-del-book", "zone": "manuscript", "rel_file": "ch-01.md", "title": "第一章", "mode": "continue"},
            "turns": [{"role": "assistant", "speaker": "沙盒推演", "content": "後續延伸的新段落。"}],
        })
        exp = bridge.export_run_to_book(self.lib, w["id"], run["id"], bdir, target_zone="candidates", export_mode="latest")

        applied = bridge.apply_candidate_to_chapter(
            bdir, "manuscript", "ch-01.md", "candidates", exp["filename"], mode="append"
        )
        self.assertTrue(os.path.isfile(os.path.join(bdir, applied["backup_path"])))
        with open(orig_ch, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("title: 第一章", text)
        self.assertIn("原本的內容。", text)
        self.assertIn("後續延伸的新段落。", text)
        self.assertLess(text.index("原本的內容。"), text.index("後續延伸的新段落。"))

        # 刪除單一場景沙盒
        workspace.delete_run(self.lib, w["id"], run["id"])
        self.assertEqual(workspace.list_runs(workspace.safe_world_dir(self.lib, w["id"])), [])

        # 刪除整個沙盒世界
        workspace.delete_world(self.lib, w["id"])
        self.assertEqual([x["id"] for x in workspace.list_worlds(self.lib) if x["id"] == w["id"]], [])

    def test_style_import_and_prompt_injection(self):
        bdir = self._make_sample_book("style-book")
        style_file = os.path.join(bdir, "bible", "style.md")
        os.makedirs(os.path.dirname(style_file), exist_ok=True)
        with open(style_file, "w", encoding="utf-8") as f:
            f.write("---\ntype: style\n---\n\n# 本書文風\n\n冷峻寫實，多用短句。\n")

        w = bridge.ensure_world_for_book(self.lib, bdir, "style-book", book_title="文風測試書")
        loaded = workspace.load_world(self.lib, w["id"])
        self.assertIn("冷峻寫實", loaded["style"])

        run = workspace.create_run(self.lib, w["id"], {
            "title": "續寫｜第一章",
            "source_chapter": {"book_id": "style-book", "zone": "manuscript", "rel_file": "ch-01.md", "title": "第一章", "mode": "continue"},
        })
        sys_prompt = prompts.build_system_prompt(loaded, run, library_dir=self.lib)
        self.assertIn("【本書文風規範（優先於一般寫作技法）】", sys_prompt)
        self.assertIn("冷峻寫實，多用短句。", sys_prompt)


if __name__ == "__main__":
    unittest.main()
